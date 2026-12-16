from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server  # noqa: E402


class StudioRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="geo_silhouette_v4_test_")
        self.base = Path(self.temp.name)
        self.old_output = server.OUTPUT
        self.old_queue = list(server.render_queue)
        self.old_state = dict(server.state)
        self.old_process = server.process
        self.old_pause = server.current_pause_file
        server.OUTPUT = self.base / "output"
        server.OUTPUT.mkdir(parents=True, exist_ok=True)
        server.render_queue.clear()
        server.process = None
        server.current_pause_file = None
        server.state.update({
            "running": False, "status": "idle", "stage": "idle", "message": "Ready",
            "logs": [], "started": None, "finished": None, "outputs": [],
            "command": [], "return_code": None, "progress": 0, "frames_done": 0,
            "frames_total": 0, "render_fps": 0.0, "eta_seconds": None, "job_id": None,
            "active_pid": None, "performance": None, "grid_style": None,
            "can_pause": False, "queued_jobs": [],
        })

    def tearDown(self):
        server.OUTPUT = self.old_output
        server.render_queue.clear()
        server.render_queue.extend(self.old_queue)
        server.state.clear()
        server.state.update(self.old_state)
        server.process = self.old_process
        server.current_pause_file = self.old_pause
        self.temp.cleanup()

    def _settings(self):
        return server.RenderSettings(single_frame=True, num_frames=1, country="LKA", countries=["LKA"])

    def test_atomic_json_backup_repairs_corrupt_primary(self):
        path = self.base / "settings.json"
        server._json_write_atomic(path, {"revision": 1})
        server._json_write_atomic(path, {"revision": 2})
        path.write_text("{broken", encoding="utf-8")
        recovered = server._load_json(path, {})
        self.assertEqual(recovered["revision"], 1)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["revision"], 1)

    def test_queue_is_restored_from_disk(self):
        job_dir = server.OUTPUT / "job_queued_test"
        job_dir.mkdir()
        settings = self._settings()
        created = "2026-12-16T10:00:00+05:30"
        record = {
            "job_id": "queued_test", "settings": settings.model_dump(),
            "source_video": "source.mp4", "source_snapshot": "source.mp4",
            "created": created, "queued_at": created, "status": "queued", "stage": "queued",
            "command": [sys.executable, str(job_dir / "main.py")], "render_file": "frame.png",
            "frames_done": 0, "frames_total": 1, "progress": 0,
        }
        server._json_write_atomic(job_dir / "job.json", record)
        with patch.object(server, "_advance_render_queue", lambda: None):
            server._restore_runtime_state()
        self.assertEqual(len(server.render_queue), 1)
        self.assertEqual(server.render_queue[0]["job_id"], "queued_test")
        self.assertEqual(server.state["queued_jobs"][0]["job_id"], "queued_test")

    def test_pending_job_is_recovered_into_queue_after_server_restart(self):
        job_id = "pending_recovery"
        job_dir = server.OUTPUT / f"job_{job_id}"
        job_dir.mkdir()
        (job_dir / "source.mp4").write_bytes(b"source-video-snapshot")
        settings = self._settings()
        created = "2026-12-16T10:00:00+05:30"
        record = {
            "job_id": job_id, "settings": settings.model_dump(),
            "source_video": "source.mp4", "source_snapshot": "source.mp4",
            "created": created, "status": "pending", "stage": "pending",
            "command": [sys.executable, str(job_dir / "main.py")], "render_file": "frame.png",
            "frames_done": 0, "frames_total": 1, "progress": 0,
        }
        server._json_write_atomic(job_dir / "job.json", record)
        with patch.object(server, "_advance_render_queue", lambda: None):
            server._restore_runtime_state()
        self.assertEqual(len(server.render_queue), 1)
        self.assertEqual(server.render_queue[0]["job_id"], job_id)
        saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "queued")
        self.assertIn("Recovered", saved["message"])

    def test_orphaned_renderer_is_reconnected_and_validated_after_server_restart(self):
        job_id = "reattach_test"
        job_dir = server.OUTPUT / f"job_{job_id}"
        job_dir.mkdir()
        render_file = job_dir / "frame.png"
        script = job_dir / "main.py"
        script.write_text(
            "import sys, time\n"
            "from PIL import Image\n"
            "time.sleep(1.0)\n"
            "Image.new('RGB', (2, 2), (12, 34, 56)).save(sys.argv[1])\n"
            "print('Detached render completed', flush=True)\n",
            encoding="utf-8",
        )
        log_path = job_dir / "engine.log"
        pid_file = job_dir / "renderer.pid"
        launcher = job_dir / "launcher.py"
        launcher.write_text(
            "import os, subprocess, sys\n"
            "script, output, log_path, pid_path = sys.argv[1:]\n"
            "log = open(log_path, 'a', encoding='utf-8', buffering=1)\n"
            "kwargs = {'start_new_session': True} if os.name != 'nt' else {'creationflags': 0x00000008 | 0x00000200}\n"
            "child = subprocess.Popen([sys.executable, script, output], cwd=os.path.dirname(script), stdout=log, stderr=subprocess.STDOUT, **kwargs)\n"
            "open(pid_path, 'w', encoding='ascii').write(str(child.pid))\n",
            encoding="utf-8",
        )
        subprocess.run([sys.executable, str(launcher), str(script), str(render_file), str(log_path), str(pid_file)],
                       check=True, timeout=5)
        pid = int(pid_file.read_text(encoding="ascii"))
        try:
            pid_created = None
            if server.psutil is not None:
                pid_created = server.psutil.Process(pid).create_time()
            settings = self._settings()
            created = "2026-12-16T10:00:00+05:30"
            record = {
                "job_id": job_id, "settings": settings.model_dump(),
                "source_video": "source.mp4", "created": created,
                "started": time.time(), "status": "running", "stage": "rendering",
                "command": [sys.executable, str(script), str(render_file)],
                "render_file": "frame.png", "pid": pid, "pid_created": pid_created,
                "source_fps": 30, "sample_fps": 30, "frames_done": 0, "frames_total": 1,
                "progress": 0,
            }
            server._json_write_atomic(job_dir / "job.json", record)
            with patch.object(server, "_advance_render_queue", lambda: None):
                server._restore_runtime_state()
                deadline = time.time() + 10
                while time.time() < deadline and server.state.get("running"):
                    time.sleep(0.1)
            self.assertEqual(server.state["status"], "complete")
            self.assertTrue(render_file.exists())
            self.assertTrue((server.OUTPUT / f"job_{job_id}_frame.png").exists())
            saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "complete")
            self.assertEqual(saved["return_code"], 0)
        finally:
            if server.psutil is not None:
                try:
                    proc = server.psutil.Process(pid)
                    if proc.is_running():
                        proc.terminate()
                        proc.wait(timeout=3)
                except (server.psutil.NoSuchProcess, server.psutil.TimeoutExpired, OSError):
                    pass

    def test_interrupted_job_can_be_retried_into_persistent_queue(self):
        old_dir = server.OUTPUT / "job_old_retry"
        old_dir.mkdir()
        (old_dir / "source.mp4").write_bytes(b"source-video-snapshot")
        settings = self._settings()
        server._json_write_atomic(old_dir / "job.json", {
            "job_id": "old_retry", "settings": settings.model_dump(),
            "source_video": "sample.mp4", "status": "interrupted",
            "created": "2026-12-16T10:00:00+05:30", "render_file": "frame.png",
        })
        server.state["running"] = True
        result = server.retry_job("old_retry")
        self.assertTrue(result["queued"])
        self.assertEqual(len(server.render_queue), 1)
        retry_dir = server.render_queue[0]["job_dir"]
        retry_record = json.loads((retry_dir / "job.json").read_text(encoding="utf-8"))
        self.assertEqual(retry_record["status"], "queued")
        self.assertEqual(retry_record["retry_of"], "old_retry")
        self.assertTrue((retry_dir / "source.mp4").is_file())

    def test_http_api_smoke_routes(self):
        from fastapi.testclient import TestClient
        with TestClient(server.app) as client:
            for route in ("/", "/api/health", "/api/status", "/api/jobs", "/api/projects", "/api/presets", "/api/cache", "/api/diagnostics"):
                response = client.get(route)
                self.assertEqual(response.status_code, 200, f"{route}: {response.text[:300]}")

    def test_job_list_exposes_retryable_failed_job(self):
        job_dir = server.OUTPUT / "job_retry_test"
        job_dir.mkdir()
        (job_dir / "source.mp4").write_bytes(b"source")
        server._json_write_atomic(job_dir / "job.json", {
            "job_id": "retry_test", "status": "interrupted", "created": "2026-12-16T10:00:00+05:30",
            "source_video": "example.mp4", "message": "Interrupted during test.",
        })
        jobs = server.list_jobs()
        self.assertEqual(jobs[0]["job_id"], "retry_test")
        self.assertTrue(jobs[0]["retryable"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
