These are synthetic, whole server exchanges captured on isolated migrated
PostgreSQL through the pinned engine's actual GET, Edit, approval, plan writer
and activation transaction. `exchange.json` records the immutable engine SHA,
source hashes, input/completion hashes, original schema failures and zero
provider calls. The producer and declared inputs are preserved beside it.

The historical input exporter omitted a terminal newline. The authored
`v1/inputs.json` copy appends exactly one LF to those original bytes; the
fixture integrity guard removes exactly that one LF and verifies the original
captured SHA-256 and unchanged JSON values. It rejects missing/double LF,
CRLF substitution and changed payloads. The historical `input_sha256` remains
truthful; producer, completions and exchange bytes are unchanged. This is a
lossless source-format transport, without trimming or a text-gate exception.

The legacy raw frontend plan omitted required current fields. Completions are
explicit synthetic test inputs made before canonical signing; they are not
production defaults. Empty medication text is withheld, not inferred. The
original incomplete inputs remain as negative evidence. Native Russian uses
the supplied English/Russian pairs; the clinically equivalent `последние
сутки` remains a strict numeric-format negative, and the positive explicitly
states `24 часа`. Other locale markers prove structure only, not translation
quality. The empty-safety media case records actual REQUIRED_SECTION_BLANK
refusal independently of optional media. No review or patient identity may be
transplanted onto another body, revision or case.
