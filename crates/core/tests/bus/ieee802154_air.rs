//! Exercise the tracked transmission API from outside the core crate.
use labwired_core::peripherals::ieee802154_air::Ieee802154AirBus;

#[test]
fn reset_then_retry_keeps_only_the_retry_deliverable() {
    let air = Ieee802154AirBus::new();
    let tx = air.register().unwrap();
    let rx = air.register().unwrap();
    let packet = vec![0x01, 0, 7, 0, 0];
    let start = 1_000_000;
    let (end, first) = air.transmit_tracked(tx, 11, packet.clone(), start);
    let first = first.unwrap();
    let reset = start + (end - start) / 2;
    air.abort_transmission(first, reset);

    // Reuse the same radio and bytes before the original burst would have ended.
    let retry = reset + 1;
    assert!(retry < end);
    let (done, second) = air.transmit_tracked(tx, 11, packet.clone(), retry);
    let second = second.unwrap();
    assert_ne!(first, second);
    air.abort_transmission(first, retry + 1);

    assert!(air.cca_busy(rx, 11, start, reset));
    assert!(!air.cca_busy(rx, 11, reset, retry));
    let received = air.take_received(rx, 0, done);
    assert_eq!(received.len(), 1);
    assert_eq!(received[0].seq, second);
    assert_eq!(received[0].mpdu, packet);
    assert_eq!(air.late_publications(), 0);
}
