import unittest
from h3_prompt_compiler import validate_h3_prompt

from h3_video_modes import (
    GAME_CG_MODE,
    I2V_GROUP_CLASS,
    I2V_MODEL,
    compile_i2v_prompt,
    compile_negative_prompt,
    compile_style_lead,
    director_node_task_type,
    inject_i2v_execution_nodes,
    resolve_task_mode,
    verify_i2v_graph_binding,
)


def sample_timeline(task_type="i2v"):
    row = {
        "slot": "i2v_first_frame",
        "asset_id": "a919279190c4",
        "name": "49 Phoenix keyframe",
        "file": "a919279190c4.png",
        "sha256": "a" * 64,
        "comfy_filename": "a919279190c4.png",
    }
    return {
        "global": {"prompt": ""},
        "segments": [{"prompt": "opening frame source"}],
        "selectionManifest": [row],
        "requestedSettings": {"task_type": task_type, "planned_duration_seconds": 5.167},
        "i2vFirstFrame": {key: row[key] for key in ("asset_id", "sha256", "file", "comfy_filename")},
    }


def sample_graph():
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_ref2va_pruned_int8_convrot.safetensors"}},
        "5": {"class_type": "MiniMaxH3Director", "inputs": {"task_type": "r2v"}},
    }


class H3VideoModeTests(unittest.TestCase):
    def test_i2v_director_node_uses_canonical_mode_not_display_label(self):
        self.assertEqual(director_node_task_type("i2v", "i2v — 图生视频"), "i2v")
        self.assertEqual(director_node_task_type("r2v", "r2v — 参考主体生视频"), "r2v — 参考主体生视频")

    def test_explicit_i2v_does_not_downgrade(self):
        self.assertEqual(resolve_task_mode({"requested_task_type": "i2v"}, has_motion_video=False), "i2v")
        with self.assertRaises(ValueError):
            resolve_task_mode({"requested_task_type": "i2v"}, has_motion_video=True)

    def test_legacy_defaults_remain_r2v_and_rv2v(self):
        self.assertEqual(resolve_task_mode({}, has_motion_video=False), "r2v")
        self.assertEqual(resolve_task_mode({}, has_motion_video=True), "rv2v")

    def test_game_cg_prompt_and_negative_terms(self):
        lead = compile_style_lead("space opera palette", GAME_CG_MODE).lower()
        self.assertIn("anime 3d", lead)
        self.assertIn("hard-surface mecha", lead)
        self.assertIn("physically based metallic materials", lead)
        self.assertIn("epic space battle", lead)
        self.assertIn("large-scale energy effects", lead)
        negative = compile_negative_prompt(GAME_CG_MODE).lower()
        self.assertNotIn("cgi", negative)
        self.assertNotIn("3d render", negative)
        self.assertNotIn("game engine", negative)
        self.assertIn("cgi", compile_negative_prompt("live_action").lower())

    def test_i2v_army_prompt_uses_requested_subject_and_action(self):
        prompt = compile_i2v_prompt(
            motion="Six distinct mecha advance together; preserve spacing and colors.",
            scene="A broad orbital formation above a blue planet.",
            camera="A lateral tracking move.",
            style="Anime 3D game CG.",
            visual_mode=GAME_CG_MODE,
            soundscape="Thrusters and distant impacts.",
            music="A restrained orchestral pulse.",
        ).lower()
        self.assertIn("six distinct mecha advance together", prompt)
        self.assertIn("preserve spacing and colors", prompt)
        self.assertIn("broad orbital formation", prompt)
        self.assertIn("lateral tracking move", prompt)
        self.assertIn("anime 3d cinematic game trailer", prompt)
        self.assertNotIn("orange-red phoenix", prompt)
        self.assertNotIn("heroic acceleration", prompt)

    def test_i2v_phoenix_action_is_request_driven(self):
        prompt = compile_i2v_prompt(
            motion="The orange-red phoenix turns and accelerates forward.",
            scene="An orbital battlefield.", camera="A tracking push-in.",
            style="Anime 3D game CG.", visual_mode=GAME_CG_MODE,
            soundscape="Thruster roar.", music="Trailer score.",
        ).lower()
        self.assertIn("the orange-red phoenix turns and accelerates forward", prompt)
        self.assertNotIn("wing geometry", prompt)

    def test_i2v_subject_motion_is_separate_from_camera_motion(self):
        actions = [
            ("Army", "All six mecha advance together toward screen right while maintaining formation.", "Locked camera; no pan, tilt, zoom, dolly, or orbit."),
            ("Phoenix", "The orange-red Phoenix mecha charges laterally toward screen right and yaws 25 degrees clockwise; its body translates and rotates while the planet stays fixed.", "Locked camera; no pan, tilt, zoom, dolly, or orbit."),
            ("Artillery", "The heavy artillery mecha holds its position and fires both shoulder cannons; muzzle energy pulses and recoil moves the weapon assembly.", "Locked camera; no pan, tilt, zoom, dolly, or orbit."),
        ]
        prompts = {}
        for label, motion, camera in actions:
            prompts[label] = compile_i2v_prompt(
                motion=motion, scene="A stable orbital battlefield above a blue planet.",
                camera=camera, style="Anime 3D mecha game CG.",
                visual_mode=GAME_CG_MODE, soundscape="Thrusters and weapon impacts.",
                music="Trailer score.",
            )
            prompt = prompts[label].lower()
            self.assertIn(motion.lower(), prompt)
            self.assertIn("subject action (visible object-space change)", prompt)
            self.assertIn("camera action (separate from subject motion)", prompt)
            self.assertIn("show the requested subject motion through its own object-space displacement and orientation changes", prompt)
            self.assertIn("visible as on-screen position and orientation changes", prompt)
            self.assertIn("anime 3d cinematic game trailer", prompt)
        self.assertNotIn("phoenix", prompts["Army"].lower())
        self.assertNotIn("army", prompts["Phoenix"].lower())
        self.assertNotIn("phoen", prompts["Artillery"].lower())
        self.assertNotIn("shoulder cannons", prompts["Phoenix"].lower())
        self.assertNotIn("charges laterally", prompts["Artillery"].lower())

    def test_i2v_fixed_camera_motion_prompt_passes_positive_prompt_validation(self):
        prompt = compile_i2v_prompt(
            motion=("The Phoenix mecha's thrusters ignite. The entire mecha translates clearly to screen-right "
                    "by about twelve percent of the frame width while yawing around its vertical axis by approximately 25 degrees. "
                    "It holds the new position and orientation through the end."),
            scene=("A vast blue planet and orbital battlefield matching the supplied first frame. "
                   "The planet, orbital ring, stars, debris, and distant landmarks retain fixed screen positions."),
            camera=("Static locked-off tripod composition with identical camera position, orientation, lens, and framing "
                    "from first frame to last."),
            style=("Anime 3D cinematic game CG, detailed hard-surface mecha, physically based metallic materials, "
                   "crisp armor geometry and original orange-red palette."),
            visual_mode=GAME_CG_MODE,
            soundscape="Subtle reactor hum and rising thruster roar.",
            music="N/A",
        )
        fields = validate_h3_prompt(prompt, reference_count=0)
        self.assertEqual(fields, set())
        retention = prompt.split("retention_analysis:\n", 1)[1].split("\n\ndetailed_description:", 1)[0].lower()
        self.assertIn("maintain every visible mecha's distinct silhouette", retention)
        self.assertNotRegex(retention, r"\b(?:no\s+\w|(?:do|must|should|shall)\s+not\s+|never\s+)")
        self.assertIn("object-space displacement and orientation changes", prompt.lower())
        self.assertIn("static locked-off tripod composition", prompt.lower())

    def test_i2v_graph_uses_fl2va_and_hash_bound_first_frame(self):
        timeline = sample_timeline()
        graph = sample_graph()
        inject_i2v_execution_nodes(graph, timeline)
        proof = verify_i2v_graph_binding(graph, timeline, timeline["selectionManifest"])
        self.assertEqual(graph["1"]["inputs"]["unet_name"], I2V_MODEL)
        self.assertEqual(graph["5"]["inputs"]["task_type"], "i2v")
        self.assertEqual(graph["codex_i2v_first_frame_group"]["class_type"], I2V_GROUP_CLASS)
        self.assertEqual(graph["codex_i2v_first_frame_image"]["inputs"]["image"], "a919279190c4.png")
        self.assertEqual(proof["reference"]["asset_id"], "a919279190c4")

    def test_i2v_mode_mismatch_and_frame_mismatch_are_rejected(self):
        timeline = sample_timeline("r2v")
        with self.assertRaises(ValueError):
            inject_i2v_execution_nodes(sample_graph(), timeline)
        timeline = sample_timeline()
        graph = sample_graph()
        inject_i2v_execution_nodes(graph, timeline)
        graph["codex_i2v_first_frame_image"]["inputs"]["image"] = "other.png"
        with self.assertRaises(ValueError):
            verify_i2v_graph_binding(graph, timeline, timeline["selectionManifest"])


if __name__ == "__main__":
    unittest.main()
