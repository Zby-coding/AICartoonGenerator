"""Isolated media and task copies for timeline and recovery acceptance."""
import shutil

from p22_catalog import Batch, checksum, evidence, identifier
from p22_production import audit_production


def copy_episode(source, root):
    batch = Batch(source)
    production = "A01" if batch.config["style"] == "film" else "A02"
    verified = audit_production(source, batch.config, production=production)
    if verified["status"] != "passed":
        raise ValueError(verified["errors"])
    root.mkdir()
    print(root, flush=True)
    movie = batch.last("export")
    path = evidence(source, movie["file"])
    if path.parent != source or path.suffix != ".mp4":
        raise ValueError("标准成片路径不符")
    shutil.copy2(path, root/path.name)
    fingerprints = {movie["file"]:movie["sha256"]}
    for key, items in batch.data["attempts"].items():
        if key == "export":
            continue
        for row in items:
            uid = identifier(row["id"])
            folder = root/uid
            folder.mkdir()
            for name in (uid+"/job.json", row["file"]):
                path = evidence(source, name)
                if path.parent != source/uid:
                    raise ValueError("素材与任务目录不符")
                shutil.copy2(path, folder/path.name)
                fingerprints[name] = row["sha256"] if name == row["file"] else checksum(path)
    verify_copies(source, root, fingerprints)
    return batch, fingerprints


def verify_copies(source, root, fingerprints):
    for name, digest in fingerprints.items():
        if checksum(evidence(source, name)) != digest or checksum(evidence(root, name)) != digest:
            raise ValueError(f"原素材或任务记录改变 {name}")
