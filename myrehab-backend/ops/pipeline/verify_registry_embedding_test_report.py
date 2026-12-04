"""Require every serving-contract case to execute successfully in CI."""
import sys
import xml.etree.ElementTree as ET


def verify(path):
    cases = list(ET.parse(path).getroot().iter("testcase"))
    expected = {
        "test_source_preserving_windows_and_ordinary_cache_identity": 1,
        "test_pooling_weights_bind_each_window_without_changing_singletons": 1,
        "test_invalid_vectors_and_weight_bindings_fail_closed": 9,
        "test_expired_deadline_before_dispatch_including_during_measurement": 2,
        "test_incomplete_multi_request_row_never_becomes_current": 2,
        "test_actual_local_adapter_zero_neighbor_is_rejected_without_losing_previous_group": 1,
    }
    actual = {}
    names = []
    for case in cases:
        name = case.attrib.get("name", "")
        names.append(name)
        base = name.split("[", 1)[0]
        actual[base] = actual.get(base, 0) + 1
    if actual != expected or len(names) != len(set(names)) or any(
        case.find(tag) is not None for case in cases for tag in ("skipped", "failure", "error")
    ):
        raise ValueError("Registry serving-contract cases missing, duplicated, skipped or failed")


if __name__ == "__main__":
    verify(sys.argv[1])
