import io
import logging

from app.core.secure_logging import PHIMaskingFilter, setup_secure_logging


def test_mask_sensitive_masks_url_secrets_and_email() -> None:
    filt = PHIMaskingFilter()
    text = "GET /send?api_key=supersecret&token=abc123&email=doctor@example.com"

    masked = filt.mask_sensitive(text)

    assert "supersecret" not in masked
    assert "abc123" not in masked
    assert "doctor@example.com" not in masked
    assert "api_key=***" in masked
    assert "token=***" in masked


def test_mask_sensitive_masks_keyed_clinical_freetext() -> None:
    filt = PHIMaskingFilter()

    # Keyed clinical labels + value are masked (PHI backstop).
    assert filt.mask_sensitive("diagnosis: Acute myocardial infarction") == "diagnosis=***"
    assert "Severe" not in filt.mask_sensitive("chief_complaint=Severe chest pain")
    assert "Penicillin" not in filt.mask_sensitive("allergen: Penicillin")

    # The bare word with no value (operational log) is NOT masked.
    assert filt.mask_sensitive("diagnosis validation passed") == "diagnosis validation passed"
    assert filt.mask_sensitive("complaint count=3") == "complaint count=3"


def test_filter_masks_msg_and_string_args() -> None:
    filt = PHIMaskingFilter()
    record = logging.LogRecord(
        name="test.secure",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="SMS sent to %s with token=%s",
        args=("doctor@example.com", "abc123"),
        exc_info=None,
    )

    assert filt.filter(record) is True

    rendered = record.getMessage()
    assert "doctor@example.com" not in rendered
    assert "abc123" not in rendered
    assert "do***@***" in rendered


def test_setup_secure_logging_attaches_phi_filter_to_handlers() -> None:
    root = logging.getLogger()
    logger = logging.getLogger("test.secure.attach")

    root_handler = logging.StreamHandler(io.StringIO())
    logger_handler = logging.StreamHandler(io.StringIO())
    root.addHandler(root_handler)
    logger.addHandler(logger_handler)

    try:
        setup_secure_logging()
        assert any(isinstance(f, PHIMaskingFilter) for f in root_handler.filters)
        assert any(isinstance(f, PHIMaskingFilter) for f in logger_handler.filters)
    finally:
        root.removeHandler(root_handler)
        logger.removeHandler(logger_handler)


def test_handler_output_does_not_leak_api_key_or_email() -> None:
    logger = logging.getLogger("test.secure.output")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(PHIMaskingFilter())
    logger.addHandler(handler)

    try:
        logger.info("POST /notify?api_key=verysecret&email=patient@example.com")
        out = stream.getvalue()
        assert "verysecret" not in out
        assert "patient@example.com" not in out
        assert "api_key=***" in out
    finally:
        logger.removeHandler(handler)

def test_mask_sensitive_masks_phi_backstop_values() -> None:
    filt = PHIMaskingFilter()
    samples = [
        "SSN 123-45-6789 visited clinic",
        "Card 4111-1111-1111-1111 charged",
        "Patient John Smith phone +998901234567",
        "MRN: ABC12345 DOB: 1990-01-02 address: 12 Main Street",
    ]

    masked = "\n".join(filt.mask_sensitive(s) for s in samples)

    assert "123-45-6789" not in masked
    assert "4111-1111-1111-1111" not in masked
    assert "John Smith" not in masked
    assert "+998901234567" not in masked
    assert "ABC12345" not in masked
    assert "1990-01-02" not in masked
    assert "12 Main Street" not in masked
    assert "***-**-****" in masked
    assert "****1111" in masked
    assert "Patient ***" in masked

