import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from character_compiler import (  # noqa: E402
    bind_character_package_identity,
    compile_character_references,
    select_core_character_references,
)


def compile(selected, metadata, package_id="pkg-main"):
    bound = bind_character_package_identity(selected, package_id)
    chosen, _ = select_core_character_references(bound, metadata)
    manifest = [
        {
            "asset_id": item["id"],
            "category": metadata[item["id"]].get("category", ""),
            "sha256": metadata[item["id"]].get("sha256", "sha-" + item["id"]),
        }
        for item in chosen
    ]
    return chosen, compile_character_references(chosen, manifest)


class CharacterReferenceGroupingTests(unittest.TestCase):
    def test_single_person_face_profile_and_fullbody_share_package_subject(self):
        selected = [
            {"id": "face", "slot": "character"},
            {"id": "profile", "slot": "character"},
            {"id": "full", "slot": "character"},
        ]
        metadata = {
            "face": {"category": "face", "parent": "sheet-face"},
            "profile": {"category": "profile", "parent": "sheet-profile"},
            "full": {"category": "fullbody", "parent": "sheet-full"},
        }
        chosen, result = compile(selected, metadata)
        self.assertEqual(len(result["subjects"]), 1)
        self.assertEqual({ref["subject_id"] for ref in result["reference_assets"]}, {"pkg-main"})
        self.assertEqual({item["id"] for item in chosen}, {"face", "profile", "full"})

    def test_two_explicit_people_remain_distinct(self):
        selected = [
            {"id": "person-a", "slot": "character", "subject_id": "person-A"},
            {"id": "person-b", "slot": "character", "subject_id": "person-B"},
        ]
        metadata = {
            "person-a": {"category": "face"},
            "person-b": {"category": "face"},
        }
        _, result = compile(selected, metadata)
        self.assertEqual({subject["subject_id"] for subject in result["subjects"]}, {"person-A", "person-B"})

    def test_person_and_scene_keep_separate_subject_roles(self):
        selected = [
            {"id": "face", "slot": "character"},
            {"id": "room", "slot": "scene"},
        ]
        metadata = {
            "face": {"category": "face", "parent": "old-face-sheet"},
            "room": {"category": "scene", "parent": "room-source"},
        }
        bound = bind_character_package_identity(selected, "woman-package")
        self.assertEqual(bound[0]["subject_id"], "woman-package")
        self.assertNotIn("subject_id", bound[1])
        result = compile_character_references(
            bound,
            [
                {"asset_id": "face", "category": "face", "sha256": "face-sha"},
                {"asset_id": "room", "category": "scene", "sha256": "room-sha"},
            ],
        )
        self.assertEqual({ref["subject_id"] for ref in result["reference_assets"]}, {"woman-package"})
        self.assertEqual(len(result["subjects"]), 1)
        self.assertEqual(bound[1]["slot"], "scene")


if __name__ == "__main__":
    unittest.main()
