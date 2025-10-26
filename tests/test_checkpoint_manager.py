import asyncio
import json

from src.persistence import CheckpointManager


def test_checkpoint_manager_sqlite(tmp_path):
    config_path = tmp_path / "checkpoint.json"
    db_path = tmp_path / "data" / "checkpoints.sqlite3"
    config = {
        "enabled": True,
        "backend": "sqlite",
        "namespace": "test_ns",
        "sqlite": {
            "path": str(db_path),
            "pragmas": {"journal_mode": "WAL"},
        },
    }
    config_path.write_text(json.dumps(config), encoding="utf-8")

    async def scenario():
        manager = CheckpointManager(config_path)
        saver = await manager.setup()
        assert manager.enabled is True
        assert saver is not None
        run_cfg = manager.make_config("thread-42")
        assert run_cfg["thread_id"] == "thread-42"
        assert run_cfg["checkpoint_ns"] == "test_ns"
        await manager.areset_thread("thread-42")
        await manager.aclose()

    asyncio.run(scenario())


def test_checkpoint_manager_disabled(tmp_path):
    config_path = tmp_path / "checkpoint.json"
    config = {
        "enabled": False,
        "backend": "sqlite",
    }
    config_path.write_text(json.dumps(config), encoding="utf-8")

    async def scenario():
        manager = CheckpointManager(config_path)
        saver = await manager.setup()
        assert manager.enabled is False
        assert saver is None
        cfg = manager.make_config("thread-x")
        assert cfg == {}
        await manager.aclose()

    asyncio.run(scenario())
