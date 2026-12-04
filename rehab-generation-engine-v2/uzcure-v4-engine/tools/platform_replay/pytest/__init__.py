"""Import-time stand-in so tests/conftest.py loads its hermetic settings outside pytest (no test runs here)."""
class _Any:
    def __getattr__(self, name): return _Any()
    def __call__(self, *a, **k):
        if len(a) == 1 and callable(a[0]) and not k: return a[0]
        return _Any()
fixture = mark = _Any(); param = _Any()
def __getattr__(name): return _Any()
