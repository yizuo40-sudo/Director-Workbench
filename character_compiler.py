"""Compile selected character assets into stable, explicit H3 reference roles."""

import re


REFERENCE_ROLES = {
    "face": ("face_authority", "exact facial identity, age, facial proportions, skin tone, and expression"),
    "profile": ("profile_hair_authority", "profile facial contour and hairstyle silhouette"),
    "fullbody": ("body_outfit_authority", "body proportions, clothing, outfit details, and full-length scale"),
    "sidebody": ("sidebody_silhouette_authority", "side-view body silhouette and clothing profile"),
}
IDENTITY_SLOTS = {"character", *REFERENCE_ROLES}


def _subject_key(entry: dict, metadata_by_id: dict[str, dict]) -> str:
    """Resolve the identity group for one character reference.

    Explicit subject_id/character_id is preferred. For legacy cropped assets,
    the common parent contact sheet is the stable character-package identity.
    Only assets without either binding retain the historical single-protagonist
    behavior.
    """
    explicit = str(entry.get("subject_id") or entry.get("character_id") or "").strip()
    if explicit:
        return explicit
    meta = metadata_by_id.get(str(entry.get("id", "")), {})
    parent = str(meta.get("parent") or meta.get("character_package_id") or "").strip()
    return f"parent:{parent}" if parent else "legacy:main"


def bind_character_package_identity(selected: list[dict], character_package_id: str) -> list[dict]:
    """Bind unlabelled character-slot references to their explicitly chosen package.

    The caller has already selected this package. Scene/style/prop slots and
    references carrying an explicit subject/character ID are left unchanged.
    Copies are returned so request objects are not mutated as a side effect.
    """
    package_id = str(character_package_id or "").strip()
    if not package_id:
        return [dict(entry) for entry in selected]
    bound = []
    for entry in selected:
        item = dict(entry)
        slot = str(item.get("slot", ""))
        explicit = str(item.get("subject_id") or item.get("character_id") or "").strip()
        if slot == "character" and not explicit:
            item["subject_id"] = package_id
        bound.append(item)
    return bound


def select_core_character_references(selected: list[dict], metadata_by_id: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """Choose the core face/body/profile references from a saved package.

    Packages may contain up to nine manually curated images. H3 should receive
    only the three role authorities by default so unrelated views do not dilute
    identity. The package itself remains intact; omitted refs are trace metadata.
    """
    package_refs = [entry for entry in selected if str(entry.get("slot", "")) == "character"]
    non_identity_categories = {"scene", "environment", "style", "look", "prop", "motion"}
    excluded = []
    eligible = []
    for entry in package_refs:
        asset_id = str(entry.get("id", ""))
        meta = metadata_by_id.get(asset_id, {})
        category = str(meta.get("category", "other")).lower()
        if category in non_identity_categories:
            excluded.append({"asset_id": asset_id, "name": meta.get("name", asset_id), "category": category, "reason": "scene, style, and prop images are kept out of character identity references"})
        else:
            eligible.append(entry)
    category_rank = {"face": 0, "fullbody": 1, "profile": 2, "sidebody": 3}
    groups: dict[str, list[dict]] = {}
    for entry in eligible:
        groups.setdefault(_subject_key(entry, metadata_by_id), []).append(entry)

    chosen: list[dict] = []
    for group_entries in groups.values():
        if len(group_entries) <= 3:
            group_chosen = sorted(group_entries, key=lambda entry: category_rank.get(str(metadata_by_id.get(str(entry.get("id", "")), {}).get("category", "other")).lower(), 4))
        else:
            categories: dict[str, list[dict]] = {}
            for entry in group_entries:
                category = str(metadata_by_id.get(str(entry.get("id", "")), {}).get("category", "other")).lower()
                categories.setdefault(category, []).append(entry)
            group_chosen = []
            for category in ("face", "fullbody", "profile"):
                candidates = categories.get(category, [])
                if candidates:
                    group_chosen.append(candidates[0])
            if not any(str(metadata_by_id.get(str(entry.get("id", "")), {}).get("category", "")).lower() in {"profile", "sidebody"} for entry in group_chosen):
                side_candidates = categories.get("sidebody", [])
                if side_candidates:
                    group_chosen.append(side_candidates[0])
            for entry in group_entries:
                if len(group_chosen) >= 3:
                    break
                if entry not in group_chosen:
                    group_chosen.append(entry)
            chosen_ids = {str(entry.get("id", "")) for entry in group_chosen}
            for entry in group_entries:
                asset_id = str(entry.get("id", ""))
                if asset_id not in chosen_ids:
                    meta = metadata_by_id.get(asset_id, {})
                    excluded.append({"asset_id": asset_id, "name": meta.get("name", asset_id), "category": meta.get("category", "other"), "reason": "supporting image omitted from this character's default three-reference H3 set"})
        group_chosen.sort(key=lambda entry: category_rank.get(str(metadata_by_id.get(str(entry.get("id", "")), {}).get("category", "other")).lower(), 4))
        chosen.extend(group_chosen)
    remaining = [entry for entry in selected if str(entry.get("slot", "")) != "character"]
    return chosen + remaining, excluded


def compile_character_references(selected: list[dict], selected_manifest: list[dict]) -> dict:
    """Return stable prompt role text and a hash-addressed identity reference list.

    Picture numbers follow the final sorted reference list sent to H3. This keeps
    the wording, uploaded files, and saved identity contract in the same order.
    """
    manifest_by_id = {str(item.get("asset_id", "")): item for item in selected_manifest}
    refs = []
    role_lines = []
    subjects: dict[str, dict] = {}
    for picture_index, entry in enumerate(selected, start=1):
        slot = str(entry.get("slot", "other"))
        if slot not in IDENTITY_SLOTS:
            continue
        asset_id = str(entry.get("id", ""))
        asset = manifest_by_id.get(asset_id, {})
        category = str(asset.get("category", ""))
        role, authority = REFERENCE_ROLES.get(category, ("supporting_identity_reference", "supporting identity evidence only; it must not override the face authority"))
        if slot in REFERENCE_ROLES:
            role, authority = REFERENCE_ROLES[slot]
        picture = f"<Picture {picture_index}>"
        role_line = f"{picture} is the {role.replace('_', ' ')} for {authority}."
        role_lines.append(role_line)
        subject_id = _subject_key(entry, manifest_by_id)
        ref = {
            "picture": picture_index,
            "slot": slot,
            "role": role,
            "asset_id": asset_id,
            "category": category,
            "sha256": asset.get("sha256", ""),
            "file": asset.get("file", ""),
            "subject_id": subject_id,
            "speaker_id": str(entry.get("speaker_id") or asset.get("speaker_id") or "").strip(),
            "asset_role": asset.get("asset_role", "unknown"),
        }
        refs.append(ref)
        group = subjects.setdefault(subject_id, {
            "subject_id": subject_id,
            "subject_name": str(entry.get("subject_name") or entry.get("character_name") or asset.get("subject_name") or asset.get("character_name") or "").strip(),
            "speaker_id": str(entry.get("speaker_id") or asset.get("speaker_id") or "").strip(),
            "picture_tags": [],
            "role_lines": [],
            "reference_assets": [],
        })
        if not group["subject_name"]:
            asset_name = str(asset.get("name", "")).strip()
            group["subject_name"] = re.sub(r"\s+s\d+$", "", asset_name, flags=re.I).strip()
        if not group["subject_name"].isascii():
            # H3's visual prompt contract is English-only; use an explicit
            # speaker_en mapping later or a neutral character label.
            group["subject_name"] = ""
        group["picture_tags"].append(picture)
        group["role_lines"].append(role_line)
        group["reference_assets"].append(ref)
    if not refs:
        return {"picture_tags": [], "role_lines": [], "reference_assets": [], "subjects": []}
    return {
        "picture_tags": [f"<Picture {item['picture']}>" for item in refs],
        "role_lines": role_lines,
        "reference_assets": refs,
        "subjects": list(subjects.values()),
    }
