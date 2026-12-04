"""Unit tests for distributed_lock module."""
import pytest
from unittest.mock import MagicMock


class TestMakeLockId:
    """Test _make_lock_id function."""
    
    def test_returns_positive_integer(self):
        """Should return positive integer."""
        from app.services.distributed_lock import _make_lock_id
        
        lock_id = _make_lock_id("test_ns", "test_key")
        
        assert isinstance(lock_id, int)
        assert lock_id > 0
    
    def test_same_input_same_output(self):
        """Same inputs should produce same lock_id."""
        from app.services.distributed_lock import _make_lock_id
        
        id1 = _make_lock_id("namespace", "key123")
        id2 = _make_lock_id("namespace", "key123")
        
        assert id1 == id2
    
    def test_different_key_different_output(self):
        """Different keys should produce different lock_ids."""
        from app.services.distributed_lock import _make_lock_id
        
        id1 = _make_lock_id("namespace", "key_a")
        id2 = _make_lock_id("namespace", "key_b")
        
        assert id1 != id2
    
    def test_different_namespace_different_output(self):
        """Different namespaces should produce different lock_ids."""
        from app.services.distributed_lock import _make_lock_id
        
        id1 = _make_lock_id("ns_a", "same_key")
        id2 = _make_lock_id("ns_b", "same_key")
        
        assert id1 != id2


class TestDistributedLockInit:
    """Test DistributedLock initialization."""
    
    def test_init_sets_properties(self):
        """Should set all properties correctly."""
        from app.services.distributed_lock import DistributedLock
        
        mock_db = MagicMock()
        lock = DistributedLock(mock_db, "test_ns", "test_key", timeout=60)
        
        assert lock.db == mock_db
        assert lock.namespace == "test_ns"
        assert lock.key == "test_key"
        assert lock.timeout == 60
        assert lock.acquired is False
        assert lock.lock_id > 0


class TestDistributedLockTryLock:
    """Test try_lock method."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        conn = MagicMock()
        db.connection.return_value = conn
        # DistributedLock now checks out its own connection via db.get_bind().connect()
        db.get_bind.return_value.connect.return_value = conn
        return db
    
    def test_try_lock_success(self, mock_db):
        """Should return True when lock acquired."""
        from app.services.distributed_lock import DistributedLock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = True
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = DistributedLock(mock_db, "ns", "key", timeout=0)
        result = lock.try_lock()
        
        assert result is True
        assert lock.acquired is True
    
    def test_try_lock_failure(self, mock_db):
        """Should return False when lock not acquired."""
        from app.services.distributed_lock import DistributedLock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = False
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = DistributedLock(mock_db, "ns", "key", timeout=0)
        result = lock.try_lock()
        
        assert result is False
        assert lock.acquired is False
    
    def test_try_lock_exception(self, mock_db):
        """Should return False on exception."""
        from app.services.distributed_lock import DistributedLock
        
        mock_db.connection.return_value.execute.side_effect = Exception("DB error")
        
        lock = DistributedLock(mock_db, "ns", "key", timeout=0)
        result = lock.try_lock()
        
        assert result is False


class TestDistributedLockWaitLock:
    """Test wait_lock method."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        conn = MagicMock()
        db.connection.return_value = conn
        # DistributedLock now checks out its own connection via db.get_bind().connect()
        db.get_bind.return_value.connect.return_value = conn
        return db
    
    @pytest.mark.asyncio
    async def test_wait_lock_immediate_success(self, mock_db):
        """Should return True immediately if lock available."""
        from app.services.distributed_lock import DistributedLock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = True
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = DistributedLock(mock_db, "ns", "key", timeout=5)
        result = await lock.wait_lock()
        
        assert result is True
        assert lock.acquired is True
    
    @pytest.mark.asyncio
    async def test_wait_lock_timeout(self, mock_db):
        """Should return False after timeout."""
        from app.services.distributed_lock import DistributedLock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = False
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = DistributedLock(mock_db, "ns", "key", timeout=1)  # 1 second timeout
        result = await lock.wait_lock()
        
        assert result is False


class TestDistributedLockRelease:
    """Test release method."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        conn = MagicMock()
        db.connection.return_value = conn
        # DistributedLock now checks out its own connection via db.get_bind().connect()
        db.get_bind.return_value.connect.return_value = conn
        return db
    
    def test_release_when_acquired(self, mock_db):
        """Should release lock when acquired."""
        from app.services.distributed_lock import DistributedLock
        
        lock = DistributedLock(mock_db, "ns", "key")
        lock.acquired = True
        lock._conn = mock_db.connection.return_value
        
        lock.release()
        
        lock._conn = mock_db.connection.return_value
        mock_db.connection.return_value.execute.assert_called_once()
        assert lock.acquired is False
    
    def test_release_when_not_acquired(self, mock_db):
        """Should not call DB when not acquired."""
        from app.services.distributed_lock import DistributedLock
        
        lock = DistributedLock(mock_db, "ns", "key")
        lock.acquired = False
        
        lock.release()
        
        mock_db.execute.assert_not_called()


class TestDistributedLockContextManager:
    """Test async context manager."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        conn = MagicMock()
        db.connection.return_value = conn
        # DistributedLock now checks out its own connection via db.get_bind().connect()
        db.get_bind.return_value.connect.return_value = conn
        return db
    
    @pytest.mark.asyncio
    async def test_context_manager_acquires_and_releases(self, mock_db):
        """Should acquire on enter and release on exit."""
        from app.services.distributed_lock import DistributedLock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = True
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = DistributedLock(mock_db, "ns", "key", timeout=5)
        
        async with lock:
            assert lock.acquired is True
        
        assert lock.acquired is False
    
    @pytest.mark.asyncio
    async def test_context_manager_raises_on_timeout(self, mock_db):
        """Should raise TimeoutError when lock not acquired."""
        from app.services.distributed_lock import DistributedLock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = False
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = DistributedLock(mock_db, "ns", "key", timeout=1)
        
        with pytest.raises(TimeoutError):
            async with lock:
                pass


class TestTryDistributedLock:
    """Test try_distributed_lock function."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        conn = MagicMock()
        db.connection.return_value = conn
        # DistributedLock now checks out its own connection via db.get_bind().connect()
        db.get_bind.return_value.connect.return_value = conn
        return db
    
    def test_returns_lock_on_success(self, mock_db):
        """Should return lock object when acquired."""
        from app.services.distributed_lock import try_distributed_lock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = True
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = try_distributed_lock(mock_db, "ns", "key")
        
        assert lock is not None
        assert lock.acquired is True
    
    def test_returns_none_on_failure(self, mock_db):
        """Should return None when lock not acquired."""
        from app.services.distributed_lock import try_distributed_lock
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = False
        mock_db.connection.return_value.execute.return_value = mock_result
        
        lock = try_distributed_lock(mock_db, "ns", "key")
        
        assert lock is None


class TestCheckLockStatus:
    """Test check_lock_status function."""
    
    @pytest.fixture
    def mock_db(self):
        db = MagicMock()
        conn = MagicMock()
        db.connection.return_value = conn
        # DistributedLock now checks out its own connection via db.get_bind().connect()
        db.get_bind.return_value.connect.return_value = conn
        return db
    
    def test_returns_false_when_lock_free(self, mock_db):
        """Should return False when lock is free."""
        from app.services.distributed_lock import check_lock_status
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = True  # We got it, means free
        mock_db.connection.return_value.execute.return_value = mock_result
        
        is_held = check_lock_status(mock_db, "ns", "key")
        
        assert is_held is False
    
    def test_returns_true_when_lock_held(self, mock_db):
        """Should return True when lock is held by someone."""
        from app.services.distributed_lock import check_lock_status
        
        mock_result = MagicMock()
        mock_result.scalar.return_value = False  # Couldn't get it, held
        mock_db.connection.return_value.execute.return_value = mock_result
        
        is_held = check_lock_status(mock_db, "ns", "key")
        
        assert is_held is True


class TestGetActiveLocks:
    """Test get_active_locks function."""
    
    @pytest.fixture
    def mock_db(self):
        return MagicMock()
    
    def test_returns_list_of_locks(self, mock_db):
        """Should return list of lock info."""
        from app.services.distributed_lock import get_active_locks
        
        row1 = MagicMock()
        row1.classid = 0
        row1.objid = 12345
        row1.mode = "ExclusiveLock"
        row1.granted = True
        row1.pid = 100
        
        mock_db.execute.return_value = [row1]
        
        locks = get_active_locks(mock_db)
        
        assert len(locks) == 1
        assert locks[0]["objid"] == 12345
        assert locks[0]["granted"] is True
    
    def test_handles_exception(self, mock_db):
        """Should return empty list on exception."""
        from app.services.distributed_lock import get_active_locks
        
        mock_db.execute.side_effect = Exception("Query failed")
        
        locks = get_active_locks(mock_db)
        
        assert locks == []
