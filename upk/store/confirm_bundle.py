"""Cross-check review files against both offline UPKs and their isolated test runs.

Inputs are local QA records, not proof of origin or a replacement for signature
verification in App Center. Never send the internal test directory to reviewers.
"""
import argparse
import hashlib
import json
from pathlib import Path

VERSION = "1.25.0.0010"
APP = "com.jvsheng.nasaispace"
SERVICES = {"app": "app", "speech": "app", "indexer": "app", "models": "models", "qdrant": "vectors"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(path.read_bytes())


def check_arch(arch, binary, report, inventory, device):
    require(report["arch"] == arch and report["appId"] == APP and report["version"] == VERSION
            and report["port"] == 18766 and report["compared_with_originals"] is True, "wrong build")
    require(binary.name == f"{arch}_nasync_{APP}_{VERSION}.upk" and binary.stat().st_size == report["bytes"]
            and not binary.is_symlink(), "wrong UPK")
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    require(digest == report["sha256"], "UPK digest mismatch")
    icon = Path(__file__).parent / "listing/icon.png"
    require(report["icon_sha256"] == hashlib.sha256(icon.read_bytes()).hexdigest(), "listing icon mismatch")
    images = report["images"]
    require(set(images) == {"app.tar", "models.tar", "vectors.tar"}, "missing images")
    require(inventory["architecture"] == arch and inventory["manifest"]["profile"] == "store-cpu"
            and inventory["audio_backend"] == "opt/speechlibs/faster_whisper/audio.py"
            and not inventory["errors"] and inventory["verified_files"] == inventory["expected_files"] == 29,
            "incomplete component audit")
    before = {}
    for phase in ("cold", "again"):
        runtime = read(device / (phase + ".json"))
        require(set(runtime) == set(SERVICES), "unexpected services")
        for service, role in SERVICES.items():
            live = runtime[service]
            require(live["image"] == images[role + ".tar"]["image_id"], f"untested image for {service}")
            require(live["healthy"] and live["uid"] == 1000 and live["capEff"] == 0, "runtime mismatch")
            require(before.get(service) != live["id"], f"{service} was not recreated")
            before[service] = live["id"]
        tests = read(device / (phase + "-api.json"))
        require(tests["result"] == "passed" and tests["phase"] == phase
                and tests["n"] == len(tests["checks"]) == (65 if phase == "cold" else 18),
                "incomplete acceptance")
        required = {"thumbnail", "md notice", "docx notice", "pdf notice", "pptx notice"}
        if phase == "cold":
            required.update({"fresh", "no pre-consent cookies", "opt out revokes capture", "no face recognition",
                             "project image upload", "no container control", "offline notices"})
        else:
            required.update({"owner retained", "project retained"})
        require(required <= set(tests["checks"]), "required scenarios missing")
    speech = read(device / "speech.json")
    require(speech["language"] == "en" and speech["seconds"] > 4 and speech["hits"] >= 4, "speech test failed")
    media = (device / "media-test.log").read_text()
    require(media.strip().endswith("\nOK") and media.count(" ... ok") == 2 and "jpeg_xl" in media
            and "test_gpr_preview" in media, "camera tests skipped")
    projector = read(Path(__file__).with_name("projector-evidence.json"))
    require(read(device / "projector.json") == projector["bundled"], "wrong projector")
    for key in ("embedded", "tensors", "payload_sha256", "layout_sha256"):
        require(projector["bundled"][key] == projector["upstream"][key], "projector differs from upstream")
    return digest + "  " + binary.name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    lines = []
    for arch in ("amd64", "arm64"):
        device = directory / "Evidence" / arch
        file = directory / f"{arch}_nasync_{APP}_{VERSION}.upk"
        lines.append(check_arch(arch, file, read(device/"verified.json"), read(device/"notices.json"), device))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
