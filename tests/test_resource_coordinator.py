import datetime as dt
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import resource_coordinator as rc


class ResourceCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict("os.environ", {"DIRECTOR_RESOURCE_HOME": self.temp.name})
        self.env.start()
        self.addCleanup(self.env.stop)

    def write_lease(self, owner="media", age_seconds=0):
        stamp = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age_seconds)).isoformat()
        data = {"protocol": rc.PROTOCOL, "updated_at": stamp, "phase": "ready",
                "mode": owner, "gpu_owner": owner, "listener_pids": {"8188": 123},
                "comfy_python": r"C:\Director\Comfy\python.exe",
                "gpu": {"total_mib": 24576, "used_mib": 1000, "free_mib": 23000}}
        rc.state_path().parent.mkdir(parents=True, exist_ok=True)
        rc.state_path().write_text(json.dumps(data), encoding="utf-8")
        return data

    def test_missing_lease_fails_closed(self):
        with self.assertRaisesRegex(rc.ResourceBusy, "GPU lease is missing"):
            rc.validate_live_resource_state("media")

    def test_named_gpu_mutex_serializes_separate_processes(self):
        project_root = str(Path(__file__).resolve().parents[1])
        child_code = ("import sys,time;sys.path.insert(0,sys.argv[1]);import resource_coordinator as r;"
                      "ctx=r.gpu_lock(2);ctx.__enter__();print('held',flush=True);time.sleep(.8);ctx.__exit__(None,None,None)")
        child = subprocess.Popen([sys.executable, "-c", child_code, project_root],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def clean_child():
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            child.stdout.close()
            child.stderr.close()
        self.addCleanup(clean_child)
        self.assertEqual(child.stdout.readline().strip(), "held")
        with self.assertRaisesRegex(rc.ResourceBusy, "changing GPU ownership"):
            with rc.gpu_lock(timeout=0.1):
                self.fail("second process entered an owned GPU mutex")
        return_code = child.wait(timeout=5)
        error = child.stderr.read()
        self.assertEqual(return_code, 0, error)

    def test_wrong_owner_and_expired_lease_fail_before_process_probes(self):
        self.write_lease(owner="director")
        with patch.object(rc, "_listener_process", side_effect=AssertionError("owner check must run first")):
            with self.assertRaisesRegex(rc.ResourceBusy, "does not authorize media"):
                rc.validate_live_resource_state("media")
        self.write_lease(owner="media", age_seconds=121)
        with self.assertRaisesRegex(rc.ResourceBusy, "expired"):
            rc.validate_live_resource_state("media")

    def test_live_lease_checks_pid_executable_gpu_and_ollama(self):
        self.write_lease()
        process = {"pid": 123, "exe": r"C:\Director\Comfy\python.exe",
                   "cmdline": [r"C:\Director\Comfy\python.exe", "main.py", "--port", "8188"]}
        with patch.object(rc, "_listener_process", return_value=process), \
             patch.object(rc, "_gpu_snapshot", return_value={"total_mib": 24576, "used_mib": 1000, "free_mib": 23000}), \
             patch.object(rc, "_http_json", side_effect=lambda url, **kw: {"queue_running": [], "queue_pending": [], "models": []}) as http:
            result = rc.validate_live_resource_state("media")
        self.assertEqual(result["state"]["gpu_owner"], "media")
        self.assertEqual({call.args[0] for call in http.call_args_list},
                         {"http://127.0.0.1:11435/api/ps"})

    def test_live_lease_denies_changed_pid_and_resident_text_model(self):
        self.write_lease()
        def changed_pid(port):
            return {"pid": 999 if port == 8188 else 123, "exe": r"C:\Director\Comfy\python.exe",
                    "cmdline": ["python.exe", "main.py", "--port", "8188"]}
        with patch.object(rc, "_listener_process", side_effect=changed_pid):
            with self.assertRaisesRegex(rc.ResourceBusy, "PID changed"):
                rc.validate_live_resource_state("media")
        self.write_lease()
        process = {"pid": 123, "exe": r"C:\Director\Comfy\python.exe", "cmdline": ["python.exe", "main.py", "--port", "8188"]}
        with patch.object(rc, "_listener_process", return_value=process), \
             patch.object(rc, "_gpu_snapshot", return_value={"total_mib": 24576, "used_mib": 1000, "free_mib": 23000}), \
             patch.object(rc, "_http_json", return_value={"queue_running": [], "queue_pending": [], "models": [{"name": "model"}]}):
            with self.assertRaisesRegex(rc.ResourceBusy, "still resident"):
                rc.validate_live_resource_state("media")

    def test_gpu_device_change_denies_admission(self):
        self.write_lease()
        process = {"pid": 123, "exe": r"C:\Director\Comfy\python.exe", "cmdline": ["python.exe", "main.py", "--port", "8188"]}
        with patch.object(rc, "_listener_process", return_value=process), \
             patch.object(rc, "_gpu_snapshot", return_value={"total_mib": 16384, "used_mib": 1000, "free_mib": 15000}):
            with self.assertRaisesRegex(rc.ResourceBusy, "differs from the lease device"):
                rc.validate_live_resource_state("media")

    def test_standalone_cold_claim_is_persisted_only_after_hardware_checks(self):
        process = {"pid": 123, "exe": r"C:\\Director\\Comfy\\python.exe",
                   "cmdline": ["python.exe", "main.py", "--port", "8188"]}
        with (patch.object(rc, "ensure_comfy_idle"), patch.object(rc, "_http_json", return_value={"models": []}),
              patch.object(rc, "_capture_listener_pids", return_value={"8188": 123}),
              patch.object(rc, "_listener_process", return_value=process),
              patch.object(rc, "_gpu_snapshot", return_value={"total_mib": 24576, "used_mib": 1000, "free_mib": 23000})):

            result = rc.validate_or_claim_standalone_media()
        self.assertEqual(result["mode"], "media")
        self.assertEqual(result["claim_mode"], "standalone_observed")

    def test_standalone_claim_rejects_insufficient_vram_and_corrupt_lease(self):
        process = {"pid": 123, "exe": r"C:\\Director\\Comfy\\python.exe",
                   "cmdline": ["python.exe", "main.py", "--port", "8188"]}
        with (patch.object(rc, "ensure_comfy_idle"), patch.object(rc, "_http_json", return_value={"models": []}),
              patch.object(rc, "_capture_listener_pids", return_value={"8188": 123}),
              patch.object(rc, "_listener_process", return_value=process),
              patch.object(rc, "_gpu_snapshot", return_value={"total_mib": 24576, "used_mib": 5000, "free_mib": 19000})):

            with self.assertRaisesRegex(rc.ResourceBusy, "requires 21.0 GiB"):
                rc.validate_or_claim_standalone_media()
        self.write_lease()
        rc.state_path().write_text("{broken", encoding="utf-8")
        with patch.object(rc, "record_ready", side_effect=AssertionError("corrupt lease must not be reset")):
            with self.assertRaisesRegex(rc.ResourceBusy, "unreadable"):
                rc.validate_or_claim_standalone_media()


if __name__ == "__main__":
    unittest.main()
