"""
Integration and Unit Tests for CodeT5 Local Behavioral Analysis Service
Verifies:
1. Configured model files and configuration validity
2. Output JSON parsing, repair, and validation
3. Rejection of invalid categories (only 10 permitted categories)
4. Clean extraction of method bodies (excluding declarations and outer braces)
5. Comparison logic (added, removed, retained categories)
6. Local AI body comparison pipeline without external API keys
7. Dataset ground-truth schema and category validity
8. FastAPI /health, /analyze, and /analyze_pipeline endpoints (and removal of /metrics)
"""

import sys
import json
import pytest
from pathlib import Path

# Ensure project root is in sys.path so inference_service and src can be imported
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from fastapi.testclient import TestClient

import inference_service
from inference_service import (
    app,
    MODEL_DIR,
    PERMITTED_CATEGORIES,
    validate_and_parse_output,
    compute_comparison,
    clean_json_string,
    model_state,
)
from src.method_parser import MethodParser
from src.signature_checker import SignatureChecker
from src.ai_explainer import generate_ai_body_comparison


DATASET_PATH = BASE_DIR / "dataset" / "behaviour_changes_dataset_270.json"
MODEL_PATH = Path(MODEL_DIR)


def test_1_model_files_exist():
    """Verify that the configured fine-tuned CodeT5 directory contains all model artifacts."""
    assert MODEL_PATH.exists(), f"Model directory missing at {MODEL_PATH}"
    assert (MODEL_PATH / "config.json").exists()
    assert (MODEL_PATH / "model.safetensors").exists()
    assert (MODEL_PATH / "tokenizer.json").exists()
    assert (MODEL_PATH / "tokenizer_config.json").exists()
    assert (MODEL_PATH / "generation_config.json").exists()

    with open(MODEL_PATH / "config.json", "r", encoding="utf-8") as f:
        config = json.load(f)
    assert config.get("model_type") == "t5"
    assert "T5ForConditionalGeneration" in config.get("architectures", [])


def test_2_permitted_categories_completeness():
    """Verify all 10 mandated behavioral categories are recognized."""
    expected = {
        "STATE_MUTATION",
        "DATABASE_WRITE",
        "DATABASE_READ",
        "EXTERNAL_CALL",
        "FILE_OPERATION",
        "LOGGING",
        "EXCEPTION_BEHAVIOR",
        "OUTPUT_BEHAVIOR",
        "CALCULATION_TRANSFORMATION",
        "VALIDATION_CONTROL_FLOW",
    }
    assert PERMITTED_CATEGORIES == expected
    assert len(PERMITTED_CATEGORIES) == 10


def test_3_output_validation_success_and_quote_repair():
    """Test parsing of valid CodeT5 JSON and markdown/quote-repaired output."""
    raw_output = json.dumps({
        "old_method": {
            "categories": ["DATABASE_READ", "LOGGING"],
            "method_body": "accountRepository.findById(id);\nlogger.info(\"Read done\");"
        },
        "new_method": {
            "categories": ["DATABASE_READ", "DATABASE_WRITE", "LOGGING"],
            "method_body": "accountRepository.save(account);\nlogger.info(\"Saved\");"
        }
    })

    result = validate_and_parse_output(raw_output)
    assert result["old_method"]["categories"] == ["DATABASE_READ", "LOGGING"]
    assert "DATABASE_WRITE" in result["new_method"]["categories"]
    assert result["old_method"]["method_body"].startswith("accountRepository")

    fenced = f"```json\n{raw_output}\n```"
    assert clean_json_string(fenced).startswith("{")
    assert validate_and_parse_output(fenced) == result


def test_4_output_validation_rejects_unsupported_categories():
    """Verify categories outside the 10 permitted categories are strictly rejected."""
    raw_output = json.dumps({
        "old_method": {
            "categories": ["DATABASE_READ", "HALLUCINATED_CATEGORY", "NETWORK_CALL"],
            "method_body": "foo();"
        },
        "new_method": {
            "categories": ["STATE_MUTATION", "INVALID_DRIFT_TYPE"],
            "method_body": "bar();"
        }
    })

    result = validate_and_parse_output(raw_output)
    assert result["old_method"]["categories"] == ["DATABASE_READ"]
    assert result["new_method"]["categories"] == ["STATE_MUTATION"]


def test_5_output_validation_handles_malformed_json_safely():
    """Verify malformed JSON raises descriptive ValueError without server crash."""
    with pytest.raises(ValueError, match="Failed to parse model generation as JSON|no valid JSON object"):
        validate_and_parse_output("This is not JSON at all.")

    with pytest.raises(ValueError, match="missing required key 'new_method'"):
        validate_and_parse_output('{"old_method": {"categories": [], "method_body": ""}}')


def test_6_method_body_strips_outer_braces():
    """Ensure outer braces are stripped from method bodies if present."""
    raw_output = json.dumps({
        "old_method": {
            "categories": ["LOGGING"],
            "method_body": "{\n    logger.info(\"test\");\n}"
        },
        "new_method": {
            "categories": ["LOGGING"],
            "method_body": "logger.info(\"test\");"
        }
    })
    result = validate_and_parse_output(raw_output)
    assert result["old_method"]["method_body"] == 'logger.info("test");'


def test_7_behavioral_comparison_delta_logic():
    """Verify comparison accurately identifies added, removed, and retained categories."""
    old_cats = ["DATABASE_READ", "FILE_OPERATION", "LOGGING"]
    new_cats = ["DATABASE_READ", "DATABASE_WRITE", "EXCEPTION_BEHAVIOR"]

    comp = compute_comparison(old_cats, new_cats)
    assert set(comp.added_categories) == {"DATABASE_WRITE", "EXCEPTION_BEHAVIOR"}
    assert set(comp.removed_categories) == {"FILE_OPERATION", "LOGGING"}
    assert set(comp.retained_categories) == {"DATABASE_READ"}
    assert comp.drift_detected is True

    same_comp = compute_comparison(old_cats, old_cats)
    assert same_comp.added_categories == []
    assert same_comp.removed_categories == []
    assert same_comp.retained_categories == old_cats
    assert same_comp.drift_detected is False


def test_8_no_groq_dependencies_in_pipeline(monkeypatch):
    """Confirm the 4-stage pipeline runs locally without requiring GROQ_API_KEY or GEMINI_API_KEY."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    parser = MethodParser()
    checker = SignatureChecker()

    v1_code = "public void doAction(String s) { System.out.println(s); }"
    v2_code = "public void doAction(String s) { if (s == null) throw new RuntimeException(); }"

    v1 = parser.parse(v1_code)
    v2 = parser.parse(v2_code)
    sig_res = checker.check(v1, v2)
    assert sig_res.is_same_signature is True

    comparison = generate_ai_body_comparison(
        old_body=v1.body,
        new_body=v2.body,
        old_categories=["LOGGING"],
        new_categories=["EXCEPTION_BEHAVIOR", "VALIDATION_CONTROL_FLOW"],
        added_categories=["EXCEPTION_BEHAVIOR", "VALIDATION_CONTROL_FLOW"],
        removed_categories=["LOGGING"],
        retained_categories=[],
        method_name=v1.name,
        signature_str=v1.signature_str,
    )
    assert comparison["ai_source"] == "Local Semantic AI Engine"
    assert "body_comparison_explanation" in comparison
    assert "overview" in comparison
    assert "code_diff" in comparison


def test_9_dataset_ground_truth_parsing():
    """Verify that dataset entries conform to expected schema and categories."""
    assert DATASET_PATH.exists(), f"Dataset file not found at {DATASET_PATH}"
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        records = json.load(f)

    assert len(records) >= 270
    sample = records[0]
    assert "input" in sample
    assert "output" in sample

    output_data = json.loads(sample["output"])
    assert "old_method" in output_data
    assert "new_method" in output_data

    for cat in output_data["old_method"]["categories"]:
        assert cat in PERMITTED_CATEGORIES
    for cat in output_data["new_method"]["categories"]:
        assert cat in PERMITTED_CATEGORIES


def test_10_fastapi_health_analyze_and_removed_metrics():
    """Test /health, /analyze validation, and verify legacy /metrics endpoint is removed."""
    with TestClient(app) as client:
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        health_data = health_resp.json()
        assert "permitted_categories" in health_data
        assert len(health_data["permitted_categories"]) == 10

        bad_resp = client.post("/analyze", json={"old_method": "", "new_method": ""})
        assert bad_resp.status_code == 400

        metrics_resp = client.get("/metrics")
        assert metrics_resp.status_code == 404


def test_11_fastapi_analyze_pipeline_signature_mismatch():
    """Verify that /analyze_pipeline correctly detects and reports signature mismatch."""
    with TestClient(app) as client:
        payload = {
            "old_method": "public int calculate(int x) { return x * 2; }",
            "new_method": "public double calculate(double x) { return x * 2.0; }"
        }
        resp = client.post("/analyze_pipeline", json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "signature_mismatch"
        assert data["stage2_signature"]["is_same_signature"] is False
        assert len(data["stage2_signature"]["mismatches"]) > 0
        assert data["stage3_categories"] is None
        assert data["stage4_guidance"] is None


def test_12_fastapi_analyze_pipeline_empty_validation():
    """Verify that /analyze_pipeline rejects empty method inputs."""
    with TestClient(app) as client:
        bad_resp = client.post("/analyze_pipeline", json={"old_method": "", "new_method": ""})
        assert bad_resp.status_code == 400


def test_13_fastapi_analyze_pipeline_success_contract(monkeypatch):
    """Verify /analyze_pipeline returns the exact 4-stage schema expected by the VS Code extension."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    mocked_validated = {
        "old_method": {
            "categories": ["DATABASE_READ"],
            "method_body": "productRepository.findById(productId);",
        },
        "new_method": {
            "categories": ["DATABASE_READ", "EXTERNAL_CALL"],
            "method_body": "productRepository.findById(productId);\nproductCatalogClient.sendConfirmation(product);",
        },
    }
    monkeypatch.setattr(
        inference_service,
        "_run_codet5_inference",
        lambda old_code, new_code: ('{"mock": true}', mocked_validated),
    )

    with TestClient(app) as client:
        payload = {
            "old_method": "public void persistProduct(Long productId) { productRepository.findById(productId); }",
            "new_method": "public void persistProduct(Long productId) { productRepository.findById(productId); productCatalogClient.sendConfirmation(product); }",
        }
        resp = client.post("/analyze_pipeline", json=payload)
        assert resp.status_code == 200
        data = resp.json()

        assert data["status"] == "success"
        assert "stage6_guidance" not in data
        assert data["stage2_signature"]["is_same_signature"] is True
        assert data["stage3_categories"]["added_categories"] == ["EXTERNAL_CALL"]
        assert data["stage3_categories"]["retained_categories"] == ["DATABASE_READ"]

        s4 = data["stage4_guidance"]
        assert set(s4.keys()) == {
            "overview",
            "body_comparison_explanation",
            "code_diff",
            "added_statements",
            "removed_statements",
            "ai_source",
        }
        for removed_field in ("detailed_drift_breakdown", "failure_scenarios", "recommended_unit_tests", "developer_guidance"):
            assert removed_field not in s4


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
