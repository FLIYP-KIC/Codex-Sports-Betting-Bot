from __future__ import annotations

import json
import re
from pathlib import Path


MANIFEST_DIR = Path(__file__).resolve().parents[1] / "docs" / "model-artifacts"


def test_model_manifests_are_sanitized_and_have_valid_trust_digests() -> None:
    manifests = sorted(MANIFEST_DIR.glob("*.json"))
    assert manifests

    for path in manifests:
        payload = json.loads(path.read_text())
        assert payload["schema_version"] == 1
        assert payload["source_provenance"]["exact_generation_commit"] is None
        model_file = payload["files"]["model.joblib"]
        assert model_file["committed"] is False
        assert model_file["trusted_local_artifact_only"] is True
        assert re.fullmatch(r"[0-9a-f]{64}", model_file["sha256"])
        serialized = json.dumps(payload).lower()
        assert "postgresql://" not in serialized
        assert "api_key" not in serialized
