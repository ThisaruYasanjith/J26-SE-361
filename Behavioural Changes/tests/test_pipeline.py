"""
Unit tests for the 4-stage Java Behavioral Analysis pipeline components:
- Stage 1: MethodParser
- Stage 2: SignatureChecker
- Stage 4: Local AI Method Body Comparison (ai_explainer)
"""

import sys
from pathlib import Path

# Ensure project root is in sys.path so src can be imported
BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import pytest
from src.method_parser import MethodParser
from src.signature_checker import SignatureChecker
from src.ai_explainer import generate_ai_body_comparison


def test_method_parser_snippet():
    code = """
    public double calculateDiscount(double price, int customerTier) {
        if (price < 0) {
            throw new IllegalArgumentException("Negative price");
        }
        return price * 0.10;
    }
    """
    parser = MethodParser()
    method = parser.parse(code)

    assert method.name == "calculateDiscount"
    assert method.return_type == "double"
    assert len(method.parameters) == 2
    assert method.parameters[0].type == "double"
    assert method.parameters[0].name == "price"
    assert method.parameters[1].type == "int"
    assert method.parameters[1].name == "customerTier"
    assert "public" in method.modifiers
    assert not hasattr(method, "docstring")


def test_method_parser_with_annotations_and_generics():
    code = """
    @Override
    @Deprecated
    public List<String> processEntities(Map<String, Integer> mapping, String... tags) throws IOException, SQLException {
        return new ArrayList<>();
    }
    """
    parser = MethodParser()
    method = parser.parse(code)

    assert method.name == "processEntities"
    assert "List<String>" in method.return_type
    assert len(method.parameters) == 2
    assert "Map<String, Integer>" in method.parameters[0].type
    assert "tags" in method.parameters[1].name
    assert "@Override" in method.annotations
    assert "IOException" in method.thrown_exceptions


def test_same_signature_checker_positive():
    v1_code = """
    public double calculateDiscount(double price, int customerTier) {
        return price * 0.10;
    }
    """
    v2_code = """
    public double calculateDiscount(double price, int customerTier) {
        if (customerTier > 3) {
            return price * 0.25;
        }
        return price * 0.05;
    }
    """
    parser = MethodParser()
    checker = SignatureChecker()

    v1 = parser.parse(v1_code)
    v2 = parser.parse(v2_code)
    res = checker.check(v1, v2)

    assert res.is_same_signature is True
    assert len(res.mismatches) == 0


def test_same_signature_checker_type_normalization():
    v1_code = "public List<java.lang.String> fetchNames(java.lang.String query) { return null; }"
    v2_code = "public List<String> fetchNames(String query) { return null; }"

    parser = MethodParser()
    checker = SignatureChecker()

    v1 = parser.parse(v1_code)
    v2 = parser.parse(v2_code)
    res = checker.check(v1, v2)

    assert res.is_same_signature is True


def test_same_signature_checker_negative():
    v1_code = "public double calculateDiscount(double price, int customerTier) { return 0.0; }"
    v2_code = "public double calculateDiscount(double price, String tierName) { return 0.0; }"

    parser = MethodParser()
    checker = SignatureChecker()

    v1 = parser.parse(v1_code)
    v2 = parser.parse(v2_code)
    res = checker.check(v1, v2)

    assert res.is_same_signature is False
    assert any(m.component == "parameter_type_at_1" for m in res.mismatches)


def test_same_signature_checker_name_and_param_count_mismatch():
    parser = MethodParser()
    checker = SignatureChecker()

    v1 = parser.parse("public void saveItem(String id) {}")
    v2 = parser.parse("public void updateItem(String id, int qty) {}")
    res = checker.check(v1, v2)

    assert res.is_same_signature is False
    components = {m.component for m in res.mismatches}
    assert "name" in components
    assert "parameter_count" in components


def test_ai_body_comparison_local_fallback_divergent(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    res = generate_ai_body_comparison(
        old_body="return price * 0.10;",
        new_body="if (price < 0) throw new IllegalArgumentException();\nreturn price * 0.20;",
        old_categories=["OUTPUT_BEHAVIOR", "CALCULATION_TRANSFORMATION"],
        new_categories=["OUTPUT_BEHAVIOR", "CALCULATION_TRANSFORMATION", "EXCEPTION_BEHAVIOR", "VALIDATION_CONTROL_FLOW"],
        added_categories=["EXCEPTION_BEHAVIOR", "VALIDATION_CONTROL_FLOW"],
        removed_categories=[],
        retained_categories=["OUTPUT_BEHAVIOR", "CALCULATION_TRANSFORMATION"],
        method_name="calculateDiscount",
        signature_str="public double calculateDiscount(double price)",
    )

    assert set(res.keys()) == {
        "body_comparison_explanation",
        "code_diff",
        "added_statements",
        "removed_statements",
        "overview",
        "ai_source",
    }
    assert "+ if (price < 0) throw new IllegalArgumentException();" in res["code_diff"]
    assert "- return price * 0.10;" in res["code_diff"]
    assert res["ai_source"] == "Local Semantic AI Engine"
    for removed_key in ("failure_scenarios", "recommended_unit_tests", "developer_guidance", "detailed_drift_breakdown"):
        assert removed_key not in res


def test_ai_body_comparison_local_fallback_identical(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    res = generate_ai_body_comparison(
        old_body="return x + 1;",
        new_body="return x + 1;",
        old_categories=["OUTPUT_BEHAVIOR"],
        new_categories=["OUTPUT_BEHAVIOR"],
        added_categories=[],
        removed_categories=[],
        retained_categories=["OUTPUT_BEHAVIOR"],
        method_name="increment",
        signature_str="public int increment(int x)",
    )

    assert res["added_statements"] == []
    assert res["removed_statements"] == []
    assert "identical" in res["overview"].lower()
    assert "identical" in res["code_diff"].lower()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
