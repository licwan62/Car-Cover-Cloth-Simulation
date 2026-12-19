"""Blender background worker. Its input is a private copy of the editing session."""

from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mesh_signature import mesh_signatures


PROTECTED = re.compile(r"cloth|collis|panel|sewing|布料|车衣|碰撞|版片", re.I)
SIMULATION = {"CLOTH", "COLLISION", "SOFT_BODY", "FLUID", "DYNAMIC_PAINT", "ARMATURE"}


def find_groups(snapshot, selection):
    users = defaultdict(list)
    for obj in bpy.data.objects:
        if obj.type == 'MESH':
            users[obj.data].append(obj)
    families = defaultdict(list)
    for mesh, objects in users.items():
        if (mesh.library or mesh.override_library or mesh.asset_data or mesh.use_fake_user
                or mesh.shape_keys or mesh.animation_data or mesh.keys()
                or mesh.users != len(objects) or PROTECTED.search(mesh.name)):
            continue
        if any(obj.library or obj.override_library or PROTECTED.search(obj.name)
               or (selection is not None and obj.name not in selection)
               or any(mod.type in SIMULATION for mod in obj.modifiers) for obj in objects):
            continue
        names = {re.sub(r"(?:\.\d{3,})+$", "", obj.name) for obj in objects}
        if len(names) == 1:
            families[names.pop()].append(mesh)
    possible = [family for family in families.values() if len(family) > 1]
    hashes = mesh_signatures(snapshot, {mesh.name for family in possible for mesh in family})
    for family in possible:
        matches = defaultdict(list)
        for mesh in family:
            digest = hashes.get(mesh.name)
            if digest is not None:
                matches[digest, tuple(mesh.materials)].append(mesh)
        for meshes in matches.values():
            if len(meshes) < 2:
                continue
            origins = {(ref.filepath, ref.id_name) for mesh in meshes
                       if (ref := mesh.library_weak_reference)}
            if len(origins) > 1:
                continue
            meshes.sort(key=lambda m: (m.library_weak_reference is None, len(m.name), m.name))
            yield meshes[0], [(mesh, users[mesh]) for mesh in meshes[1:]]


def project_state():
    """A compact reopen check, including per-object mesh, placement and material bindings."""
    def identity(block):
        if block is None:
            return None
        library = block.library
        path = Path(bpy.path.abspath(library.filepath, library=library.parent)).resolve() if library else None
        return (block.name, str(path) if path is not None else "")

    objects = [(identity(o), identity(o.data), identity(o.parent),
                tuple(tuple(row) for row in o.matrix_basis),
                [(m.name, m.type) for m in o.modifiers],
                [(s.link, identity(s.material)) for s in o.material_slots],
                sorted(identity(c) for c in o.users_collection)) for o in bpy.data.objects]
    scenes = [(identity(s), s.frame_current, sorted(identity(o) for o in s.objects)) for s in bpy.data.scenes]
    assets = [sorted(identity(block) for block in getattr(bpy.data, kind))
              for kind in ('meshes', 'materials', 'collections', 'images', 'texts', 'actions', 'shape_keys')]
    return hashlib.sha256(repr((sorted(objects), sorted(scenes), assets)).encode()).digest()


def process(job, output):
    snapshot = Path(bpy.data.filepath)
    selected = json.loads((job / "selection.json").read_text(encoding="utf-8"))
    selection = set(selected) if selected is not None else None
    merged = 0
    for original, duplicates in list(find_groups(snapshot, selection)):
        for mesh, owners in duplicates:
            for obj in owners:
                obj.data = original
            if mesh.users:
                raise RuntimeError("网格仍有其他引用：" + mesh.name)
            bpy.data.meshes.remove(mesh)
            merged += 1

    expected = project_state()
    stage = output.parent / (job.name + ".blend")
    if stage.exists() or output.exists():
        raise FileExistsError("目标文件已存在，请选择新文件名")
    try:
        result = bpy.ops.wm.save_as_mainfile(filepath=str(stage), copy=True, compress=True, relative_remap=True)
        if result != {'FINISHED'}:
            raise RuntimeError("无法写入优化副本")
        bpy.ops.wm.open_mainfile(filepath=str(stage), use_scripts=False)
        if project_state() != expected:
            raise RuntimeError("副本重新打开后数据不一致，已取消输出")
        # Atomically publish without overwriting a concurrently created destination.
        if os.name == "nt":
            stage.rename(output)
        else:
            os.link(stage, output)
    finally:
        stage.unlink(missing_ok=True)
    return merged


if __name__ == "__main__":
    job, output = map(Path, sys.argv[sys.argv.index("--") + 1:])
    try:
        count = process(job, output)
        message = {"merged": count}
    except Exception as exc:
        message = {"error": str(exc)}
        raise
    finally:
        (job / "result.json").write_text(json.dumps(message, ensure_ascii=False), encoding="utf-8")
