"""Summarize existing Core Perf results without deciding the gate or rerunning a guest."""

import json
from pathlib import Path


def summarize(directory: Path) -> list[str]:
    lines = ["### Measurements"]
    perf = directory / "perf-status.json"
    if perf.is_file():
        status = json.loads(perf.read_text())
        rows = status["measured"]
        modes = sum(len(row) for row in rows.values())
        lines.append(f"- Ir/step measured chips = {len(rows)}, modes = {modes}. "
                     f"Regressions recorded — {len(status['regressions'])}.")
    else:
        lines.append("- Ir/step report unavailable.")

    rtx = directory / "rtx-status.json"
    if not rtx.is_file():
        return lines + ["- RTx and RTF report unavailable."]
    status = json.loads(rtx.read_text())
    lines.append(f"- RTx and RTF failures recorded — {len(status['failures'])}.")
    rows = (status.get("rtf") or {}).get("boards", [])
    samples = [sample for row in rows if row["workload"] == "pico_oled_pwm"
               for sample in row["samples"]]
    if not samples:
        return lines + ["- Pico retirement evidence unavailable."]
    for index, sample in enumerate(samples, 1):
        retired, cycles = sample["instructions"], sample["reported_cycles"]
        if type(retired) is not int or type(cycles) is not int or cycles <= 0 or retired < 0:
            raise ValueError("invalid Pico retirement counters")
        lines.append(f"- Pico sample {index} retired {retired} instructions "
                     f"over {cycles} reported cycles ({retired / cycles:.9f} per cycle).")
    return lines


if __name__ == "__main__":
    print("\n".join(summarize(Path.cwd())))
