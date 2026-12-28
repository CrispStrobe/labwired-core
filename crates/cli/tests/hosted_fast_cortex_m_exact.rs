// LabWired - Firmware Simulation Platform
// Copyright (C) 2026 Andrii Shylenko
// SPDX-License-Identifier: MIT

//! The Cortex-M bare-ELF fast path of `labwired test` changes no observable
//! result.
//!
//! The fast path (`LABWIRED_HOSTED_FAST`, on by default) takes metrics from
//! the machine's counters instead of a per-step observer and plans CPU windows
//! at the bus's max-safe interval with exact boundaries
//! (`Machine::exact_batch_boundaries`). Each tier-1 fixture runs with it on and
//! off; result.json must be equal except `cycles`, `instructions` and
//! `metrics`, which count work: the observer over-counts Cortex-M cycles (the
//! fast path reports the machine clock) and does not count a step that only
//! enters an exception (the machine's counter does). `max_steps` already
//! counts machine steps on both paths, so where a run stops does not move. The fixtures drive UART, timers and interrupts, which is
//! where a late interrupt or a quantised peripheral cadence would show.

use std::path::PathBuf;
use std::process::Command;

fn workspace_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .to_path_buf()
}

fn run(
    name: &str,
    fixture: &str,
    system: &str,
    cycles: u64,
    fast: bool,
    trace: Option<&std::path::Path>,
) -> (serde_json::Value, String, Vec<u8>) {
    let root = workspace_root();
    let dir = labwired_cli::test_support::unique_temp_dir(&format!("labwired-hosted-fast-{name}"));
    std::fs::create_dir_all(&dir).unwrap();
    let script = dir.join("script.yaml");
    std::fs::write(
        &script,
        format!(
            "schema_version: \"1.0\"\ninputs:\n  firmware: \"{}\"\n  system: \"{}\"\nlimits:\n  max_steps: 50000000\n  max_cycles: {cycles}\n",
            root.join(fixture).display(),
            root.join(system).display(),
        ),
    )
    .unwrap();
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_labwired"));
    cmd.args(["test", "--script"])
        .arg(&script)
        .arg("--output-dir")
        .arg(&dir)
        .arg("--no-uart-stdout")
        .env("LABWIRED_HOSTED_FAST", if fast { "1" } else { "0" });
    if let Some(path) = trace {
        cmd.arg("--bus-trace-out").arg(path);
    }
    let output = cmd.output().expect("run labwired");
    let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
    let result = std::fs::read_to_string(dir.join("result.json"))
        .unwrap_or_else(|_| panic!("no result.json for {name}; stderr:\n{stderr}"));
    let uart = std::fs::read(dir.join("uart.log")).unwrap_or_default();
    (serde_json::from_str(&result).unwrap(), stderr, uart)
}

fn observable(mut r: serde_json::Value) -> serde_json::Value {
    let o = r.as_object_mut().unwrap();
    o.remove("cycles");
    o.remove("instructions");
    o.remove("metrics");
    o.get_mut("config")
        .and_then(|c| c.as_object_mut())
        .map(|c| c.remove("script"));
    r
}

#[test]
fn the_cortex_m_fast_path_reports_the_same_run() {
    // Nordic GPIO/GPIOTE observes edges at writes and external drives,
    // so all five fixtures can use exact wide windows with the scheduler.
    for (fixture, system) in [
        ("stm32f401.elf", "nucleo-f401re.yaml"),
        ("stm32l476.elf", "nucleo-l476rg.yaml"),
        ("stm32g071.elf", "nucleo-g071rb.yaml"),
        ("nrf52840.elf", "nrf52840-dk.yaml"),
        ("rp2040.elf", "rp2040-pico.yaml"),
    ] {
        let name = fixture.trim_end_matches(".elf");
        let fixture = &format!("tests/fixtures/tier1/{fixture}");
        let system = &format!("configs/systems/{system}");
        let (fast, fast_err, fast_uart) = run(name, fixture, system, 4_000_000, true, None);
        let (slow, slow_err, slow_uart) = run(
            &format!("{name}-ref"),
            fixture,
            system,
            4_000_000,
            false,
            None,
        );
        assert_eq!(
            fast_err.contains("hosted fast path"),
            labwired_core::cycle_clock::event_scheduler_enabled(),
            "{name}: wide windows engaged where they should not, or not where they should:\n{fast_err}"
        );
        assert!(
            !slow_err.contains("hosted fast path"),
            "{name}: reference run unexpectedly used wide windows"
        );
        assert!(
            !slow_uart.is_empty(),
            "{name}: the fixture printed nothing, so the check proves little"
        );
        assert_eq!(fast_uart, slow_uart, "{name}: UART differs");
        assert_eq!(
            observable(fast),
            observable(slow),
            "{name}: result.json differs"
        );
    }
}

/// Bind the guest's first sample to the INA219 transaction that supplied it.
#[cfg(not(feature = "jit-core"))]
fn assert_ina219_sample(events: &[serde_json::Value], uart: &[u8]) {
    let transfers: Vec<_> = events
        .iter()
        .filter(|e| e["payload"]["protocol"] == "i2c")
        .take(5)
        .collect();
    assert_eq!(transfers.len(), 5, "incomplete INA219 read: {transfers:?}");
    let mut bytes = [0u8; 5];
    for (i, event) in transfers.iter().enumerate() {
        let p = &event["payload"];
        assert_eq!(event["bus"], transfers[0]["bus"]);
        assert_eq!(
            p["kind"],
            ["addrwrite", "data", "addrread", "data", "data"][i]
        );
        assert_eq!(p["ack"], true);
        bytes[i] = u8::try_from(p["byte"].as_u64().unwrap()).unwrap();
    }
    // Address 0x40, pointer 0x02 (bus voltage), then a big-endian word.
    assert_eq!(bytes[..3], [0x80, 0x02, 0x81]);
    let value = u16::from_be_bytes([bytes[3], bytes[4]]);
    let output = String::from_utf8_lossy(uart);
    let sample = format!("s=1 bus=0x{value:04x}");
    let (_, after_ready) = output
        .split_once("RTF_READY c3_i2c_uart")
        .expect("missing guest startup");
    assert!(
        after_ready.lines().any(|line| line == sample),
        "expected {sample} in {output}"
    );
}

/// Compare the engine's on-wire timestamps independently of when the CLI
/// observed the console sink. Keep the full result comparison as well.
#[cfg(not(feature = "jit-core"))]
fn assert_bus_parity(fast: &[serde_json::Value], reference: &[serde_json::Value]) {
    assert!(!reference.is_empty());
    assert_eq!(fast.len(), reference.len(), "bus trace length");
    for (i, (actual, expected)) in fast.iter().zip(reference).enumerate() {
        assert!(expected["cycle"].as_u64().is_some(), "unstamped event {i}");
        assert_eq!(actual, expected, "bus event {i}");
    }
}

/// Keep the same observer on both arms so even the retirement counters
/// must match. The JIT build has its own two-arm differential.
#[cfg(not(feature = "jit-core"))]
#[test]
fn observed_rv32_windows_match_instruction_ticks() {
    // 200 ms at 160 MHz spans the sketch's 50 ms sampling period.
    const CYCLES: u64 = 32_000_000;
    let run_c3 = |name, fast| {
        let dir = labwired_cli::test_support::unique_temp_dir(name);
        std::fs::create_dir_all(&dir).unwrap();
        let trace = dir.join("bus.json");
        let result = run(
            name,
            "tests/fixtures/rtf/c3_i2c_uart/firmware.elf",
            "tests/fixtures/rtf/c3_i2c_uart/system.yaml",
            CYCLES,
            fast,
            Some(&trace),
        );
        let events: Vec<serde_json::Value> =
            serde_json::from_slice(&std::fs::read(trace).unwrap()).unwrap();
        assert_ina219_sample(&events, &result.2);
        assert_ne!(result.0["i2c_trace_evicted"], true, "incomplete bus trace");
        (result, events)
    };
    let ((fast, stderr, uart), events) = run_c3("rv32", true);
    let ((reference, slow_stderr, slow_uart), baseline_events) = run_c3("rv32-ref", false);
    assert_eq!(
        stderr.contains("hosted fast path"),
        labwired_core::cycle_clock::event_scheduler_enabled(),
        "{stderr}"
    );
    assert!(!slow_stderr.contains("hosted fast path"));
    // A wide tick interval alone still ticks after every instruction if
    // ESP setup left the CLI request cap at one.
    if labwired_core::cycle_clock::event_scheduler_enabled() {
        let cap = stderr
            .lines()
            .find_map(|line| line.split_once("exact RV32 batch cap="))
            .and_then(|(_, value)| value.trim().parse::<u64>().ok());
        assert!(cap.is_some_and(|n| n > 1), "{stderr}");
    }
    assert!(!slow_stderr.contains("exact RV32 batch cap="));
    assert_eq!(reference["stop_reason"], "max_cycles");
    assert_eq!(reference["cycles"], CYCLES);
    assert!(reference["instructions"].as_u64().unwrap() > 0);
    for field in ["instructions", "cycles", "steps_executed"] {
        assert_eq!(fast[field], reference[field], "{field}");
    }
    assert_bus_parity(&events, &baseline_events);
    assert_eq!(uart, slow_uart);
    let mut fast = fast;
    let mut reference = reference;
    let take_lines = |value: &mut serde_json::Value| {
        value.as_object_mut().unwrap().remove("uart_lines").unwrap()
    };
    let mut fast_lines = take_lines(&mut fast);
    let mut reference_lines = take_lines(&mut reference);
    assert_eq!(fast_lines["dropped_lines"], 0);
    assert_eq!(reference_lines["dropped_lines"], 0);
    let fast_lines = fast_lines["lines"].as_array_mut().unwrap();
    let reference_lines = reference_lines["lines"].as_array_mut().unwrap();
    assert_eq!(fast_lines.len(), reference_lines.len());
    for (fast_line, reference_line) in fast_lines.iter_mut().zip(reference_lines) {
        let fast_line = fast_line.as_object_mut().unwrap();
        let reference_line = reference_line.as_object_mut().unwrap();
        let exact_start = reference_line.remove("cycle").unwrap().as_u64().unwrap();
        let reference_lo = reference_line.remove("cycle_lo").unwrap().as_u64().unwrap();
        let hi = fast_line.remove("cycle").unwrap().as_u64().unwrap();
        let lo = fast_line.remove("cycle_lo").unwrap().as_u64().unwrap();
        // These are host observation windows. The device trace above compares
        // engine cycle stamps exactly on both arms.
        assert!(lo < exact_start && reference_lo < hi && exact_start <= hi);
        assert!(hi - lo <= 10_000);
        match (
            fast_line.remove("end_cycle"),
            reference_line.remove("end_cycle"),
        ) {
            (Some(fast_end), Some(reference_end)) => {
                let fast_end = fast_end.as_u64().unwrap();
                let reference_end = reference_end.as_u64().unwrap();
                assert!((reference_end..=reference_end + 10_000).contains(&fast_end));
            }
            (None, None) => {}
            _ => panic!("line termination differs"),
        }
        assert_eq!(fast_line, reference_line);
    }
    assert_eq!(observable(fast), observable(reference));
}
