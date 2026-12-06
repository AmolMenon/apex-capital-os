import os
import json
import logging
import time
from typing import Dict, Any, List, Optional
import requests

from core.config import settings

logger = logging.getLogger(__name__)

class LLMProviderException(Exception):
    """The LLM provider call failed. Messages may contain provider details and
    must never be returned verbatim to API clients (see main.py handlers)."""


class LLMNotConfiguredError(LLMProviderException):
    """No usable LLM is configured for this environment. Mapped to HTTP 503."""

class BaseLLMProvider:
    def generate_structured(self, system_prompt: str, user_prompt: str, schema: dict, model_name: str = None) -> tuple[dict, dict]:
        raise NotImplementedError
        
    def generate_text(self, system_prompt: str, user_prompt: str, model_name: str = None) -> tuple[str, dict]:
        raise NotImplementedError

class LLMProvider(BaseLLMProvider):
    """
    Unified LLM Provider Interface.
    Enforces structured JSON output, retries, timeout handling, and graceful failures.
    """
    
    @staticmethod
    def is_live_mode() -> bool:
        """Checks if the system is explicitly running in live LLM mode."""
        return settings.APEX_LLM_MODE == "live"
        
    def generate_structured(self, system_prompt: str, user_prompt: str, schema: Dict[str, Any], max_retries: int = 2, model_name: str = None) -> tuple[Dict[str, Any], Dict[str, Any]]:
        """
        Calls the LLM and enforces JSON output matching the provided schema.
        """
        is_live = self.is_live_mode()
        api_key = os.environ.get("GEMINI_API_KEY") or settings.GEMINI_API_KEY
        model_name = model_name or settings.APEX_REASONING_MODEL
        
        if is_live and not api_key:
            raise LLMNotConfiguredError(
                "LIVE MODEL VERIFICATION: BLOCKED BY MISSING CREDENTIAL\n"
                "SYSTEM IS IN LIVE MODE BUT NO API KEY CONFIGURED. "
                "Apex refuses to fall back to mocked reasoning. "
                "Configure GEMINI_API_KEY environment variable to proceed."
            )
            
        if not is_live:
            raise LLMProviderException("LLMProvider used in non-live mode! Use DeterministicTestProvider instead.")
        # (Test implementation moved to DeterministicTestProvider)

        # Live Mode Implementation. The API key travels in a header, never in the
        # URL, so it cannot leak through exception messages or logs (SYSTEM_AUDIT S3).
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
        
        # We instruct Gemini to return JSON and provide the schema in the prompt
        full_system = f"{system_prompt}\n\nCRITICAL INSTRUCTION: You MUST output ONLY valid JSON matching this schema:\n{json.dumps(schema)}"
        
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": f"{full_system}\n\n{user_prompt}"}]
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json"
            }
        }
        
        import random
        max_total_attempts = max_retries + 1
        for attempt in range(max_total_attempts):
            try:
                t0 = time.time()
                response = requests.post(url, json=payload, headers=headers, timeout=30)
                
                if response.status_code != 200:
                    error_msg = f"LLM API Error: {response.status_code} - {response.text}"
                    error_class = "UNKNOWN_ERROR"
                    if response.status_code in [401, 403]:
                        error_class = "AUTHENTICATION_FAILURE"
                    elif response.status_code == 400:
                        error_class = "INVALID_REQUEST"
                    elif response.status_code == 429:
                        if "GenerateRequestsPerDay" in response.text or "per day" in response.text.lower():
                            error_class = "DAILY_QUOTA_EXHAUSTED"
                        elif "model" in response.text.lower() and "quota" in response.text.lower() and "zero" in response.text.lower():
                            error_class = "MODEL_QUOTA_ZERO"
                        elif "tpm" in response.text.lower() or "tokens per minute" in response.text.lower():
                            error_class = "TRANSIENT_TPM_LIMIT"
                        else:
                            error_class = "TRANSIENT_RPM_LIMIT"
                    elif response.status_code >= 500:
                        error_class = "SERVER_ERROR"
                        
                    if error_class in ["DAILY_QUOTA_EXHAUSTED", "MODEL_QUOTA_ZERO", "AUTHENTICATION_FAILURE", "INVALID_REQUEST"]:
                        raise LLMProviderException(f"FAIL FAST [{error_class}]: {error_msg}")
                        
                    if attempt == max_total_attempts - 1:
                        raise LLMProviderException(f"MAX RETRIES EXCEEDED [{error_class}]: {error_msg}")
                        
                    base_delay = min(60, 2 ** attempt)
                    jitter = random.uniform(0, 0.2 * base_delay)
                    sleep_time = base_delay + jitter
                    
                    try:
                        resp_data = response.json()
                        for detail in resp_data.get("error", {}).get("details", []):
                            if detail.get("@type") == "type.googleapis.com/google.rpc.RetryInfo":
                                delay_str = detail.get("retryDelay", "0s")
                                if delay_str.endswith("s"):
                                    sleep_time = max(sleep_time, float(delay_str[:-1]))
                    except Exception:
                        pass
                        
                    print(f"Transient error ({error_class}). Sleeping for {sleep_time:.2f} seconds... (Attempt {attempt+1})")
                    time.sleep(sleep_time)
                    continue
                    
                data = response.json()
                
                try:
                    text_response = data['candidates'][0]['content']['parts'][0]['text']
                    if text_response.startswith("```json"):
                        text_response = text_response[7:-3]
                    elif text_response.startswith("```"):
                        text_response = text_response[3:-3]
                        
                    parsed_json = json.loads(text_response.strip())
                    usage = data.get("usageMetadata", {})
                    token_info = {
                        "input": usage.get("promptTokenCount", 0),
                        "output": usage.get("candidatesTokenCount", 0),
                        "latency_ms": int((time.time() - t0) * 1000)
                    }
                    return parsed_json, token_info
                except (KeyError, IndexError, json.JSONDecodeError) as e:
                    if attempt == max_total_attempts - 1:
                        raise LLMProviderException(f"Failed to parse LLM response into JSON: {str(e)}\\nRaw Response: {data}")
                    time.sleep(1)
                    continue
                    
            except requests.exceptions.RequestException as e:
                error_class = "NETWORK_ERROR"
                if attempt == max_total_attempts - 1:
                    raise LLMProviderException(f"MAX RETRIES EXCEEDED [{error_class}]: Network error connecting to LLM provider: {str(e)}")
                base_delay = min(60, 2 ** attempt)
                jitter = random.uniform(0, 0.2 * base_delay)
                time.sleep(base_delay + jitter)
                
        raise LLMProviderException("Maximum retries exceeded")

class DeterministicTestProvider(BaseLLMProvider):
    """
    Test Provider that returns deterministic outputs without hitting the LLM API.
    Zero-live-call guarantee.

    Its outputs are canned fixtures (e.g. a fixed memo about an unrelated
    company). It must never serve real users, so it can only be constructed
    when APP_ENV == "test" (SYSTEM_AUDIT 4.3).
    """

    def __init__(self):
        if settings.APP_ENV != "test":
            raise RuntimeError(
                "DeterministicTestProvider returns canned fixtures and is only allowed when APP_ENV=test."
            )
    def generate_structured(self, system_prompt: str, user_prompt: str, schema: Dict[str, Any], max_retries: int = 2, model_name: str = None) -> tuple[Dict[str, Any], Dict[str, Any]]:
        # Explicit Test Mode Path
        if "items" in schema.get("properties", {}):
            return {"items": [
                {"statement": "Nexus generated $8.0M in ARR last year.", "provenance_type": "Source Fact", "confidence_score": 99},
                {"statement": "Net Dollar Retention (NDR) exceeds 120% YoY.", "provenance_type": "Assumption", "confidence_score": 85},
                {"statement": "Management asserts a robust $20M qualified sales pipeline.", "provenance_type": "Extracted Claim", "confidence_score": 90}
            ]}, {"input": 100, "output": 50, "latency_ms": 100}
        elif "position" in schema.get("properties", {}):
            scenario = os.environ.get("MOCK_SCENARIO", "BLOCKED")
            if scenario == "CLEAR":
                return {
                    "position": "Invest. Team is strong and market is growing.",
                    "confidence": 95,
                    "supporting_claim_ids": [1],
                    "contradicting_claim_ids": [],
                    "assumption_ids": [],
                    "key_risks": [],
                    "missing_information": [],
                    "questions_to_resolve": [],
                    "conditions_that_would_change_position": []
                }, {"input": 150, "output": 80, "latency_ms": 150}
            else:
                return {
                    "position": "Hold pending ARR discrepancy clarification.",
                    "confidence": 80,
                    "supporting_claim_ids": [1],
                    "contradicting_claim_ids": [2],
                    "assumption_ids": [1, 2],
                    "key_risks": ["Revenue quality ($5.4M vs $8.0M ARR gap)"],
                    "missing_information": ["Customer churn data"],
                    "questions_to_resolve": [],
                    "conditions_that_would_change_position": []
                }, {"input": 150, "output": 80, "latency_ms": 150}
        elif "target_id" in schema.get("properties", {}):
            return {
                "target_id": "claim:2",
                "original_position": "Hold",
                "challenge_findings": "Found only $5.4M of recurring revenue in financials, contradicting the $8.0M ARR claim.",
                "new_evidence_relationships": ["challenge_finding:1->recommendation:1"],
                "assumption_status_change": "Invalidated",
                "risk_status_change": "Materialized",
                "position_before": "Invest",
                "position_after": "Hold",
                "confidence_before": 90,
                "confidence_after": 75,
                "conditions_for_reversal": ["SaaS revenue displaces professional services"],
                "unresolved_questions": ["What is true gross retention?"],
                "recommended_action": "Request true software ARR breakdown",
                "supporting_claim_ids": [1],
                "contradicting_claim_ids": [2]
            }, {"input": 200, "output": 100, "latency_ms": 200}
        elif "recommendation" in schema.get("properties", {}):
            scenario = os.environ.get("MOCK_SCENARIO", "BLOCKED")
            if scenario == "CLEAR":
                return {
                    "recommendation": "Proceed with Series A investment. Growth is strong and market position is defensible.",
                    "recommendation_type": "Invest",
                    "recommendation_confidence": 95,
                    "model_confidence": 95,
                    "supporting_claim_ids": [1],
                    "contradicting_claim_ids": [],
                    "assumption_ids": [],
                    "key_risks": [],
                    "missing_information": [],
                    "missing_critical_information": [],
                    "unresolved_disagreements": [],
                    "unresolved_conflicts": [],
                    "challenge_findings": [],
                    "critical_assumptions": [],
                    "conditions_for_reversal": ["Growth drops below 50% YoY"],
                    "next_best_action": "Issue Term Sheet",
                    "memory_objects_used": []
                }, {"input": 250, "output": 150, "latency_ms": 250}
            else:
                return {
                    "recommendation": "Do not proceed until ARR discrepancies are resolved.",
                    "recommendation_type": "Hold",
                    "recommendation_confidence": 75,
                    "model_confidence": 85,
                    "supporting_claim_ids": [1],
                    "contradicting_claim_ids": [2],
                    "assumption_ids": [1, 2, 3],
                    "key_risks": ["Revenue quality ($5.4M vs $8.0M ARR gap)"],
                    "missing_information": ["Customer churn data"],
                    "missing_critical_information": ["Customer churn data"],
                    "unresolved_disagreements": ["ARR vs Total Revenue definition"],
                    "unresolved_conflicts": ["Claim 1 ($8.0M ARR) conflicts with Claim 2 ($5.4M ARR)"],
                    "challenge_findings": ["Found only $5.4M of recurring revenue in financials, contradicting the $8.0M ARR claim."],
                    "critical_assumptions": ["Net Dollar Retention (NDR) exceeds 120% YoY"],
                    "conditions_for_reversal": ["Provide historical churn data showing >95% NDR"],
                    "next_best_action": "Request true software ARR breakdown and churn data",
                    "memory_objects_used": []
                }, {"input": 250, "output": 150, "latency_ms": 250}
        elif "memo" in schema.get("properties", {}):
            return {
                "memo": {
                    "executive_summary": "Strong core product with early traction but questions remain around TAM and GTM efficiency.",
                    "business_overview": "B2B SaaS platform for enterprise compliance.",
                    "market_opportunity": "Large but highly competitive market. True TAM may be smaller than stated $10B.",
                    "product_assessment": "Product is well-designed and solves a real pain point, as evidenced by user engagement.",
                    "traction": "Growing quickly, $1M ARR.",
                    "business_model": "Standard SaaS subscription. High gross margins.",
                    "competition": "Incumbents like AcmeCorp are slow but well-resourced.",
                    "team": "Experienced founders with domain expertise.",
                    "strengths": ["Strong domain expertise", "High user engagement"],
                    "weaknesses": ["GTM strategy is unproven", "Sales cycles are long"],
                    "key_assumptions": ["NDR will stay above 120%", "CAC will decrease over time"],
                    "evidence_quality": "Financials are unaudited but cohort data is strong.",
                    "critical_risks": ["Churn may spike after year 1", "Competition may lower prices"],
                    "open_questions": ["What is the true enterprise sales cycle length?"],
                    "recommendation": "Advance to meeting to dig into GTM metrics.",
                    "confidence": 85,
                    "next_milestones": ["Reach $2M ARR", "Hire VP Sales"]
                },
                "perspectives": {
                    "areas_of_alignment": ["The product is technically sound and solves a real problem.", "The founding team has excellent domain expertise."],
                    "areas_of_concern": ["GTM efficiency is low; CAC payback period is over 18 months.", "The target TAM may be restricted by compliance regulations in EMEA."],
                    "split_opinions": ["Whether the current pricing model can scale to enterprise customers.", "If the competitive moat is strong enough against incumbent feature-matching."]
                },
                "investor_questions": [
                    {
                        "question": "How do you plan to reduce the CAC payback period from 18 months?",
                        "importance": "High",
                        "why_ask": "18 months is too long for a Series A company and indicates GTM inefficiency.",
                        "existing_evidence": "Historical P&L shows high sales & marketing spend.",
                        "missing_evidence": "Cohort analysis breaking down CAC by channel.",
                        "how_to_prepare": "Prepare a detailed bridge showing how inbound marketing or channel partnerships will lower blended CAC."
                    }
                ],
                "decision": {
                    "outcome": "Meeting Recommended",
                    "rationale": "The team and product are strong enough to warrant a partner meeting, provided they can address the GTM efficiency concerns."
                },
                "action_plan": [
                    {
                        "title": "Clarify GTM Strategy",
                        "reason": "CAC payback is currently uninvestable for growth stages.",
                        "supporting_evidence": "Financials show CAC payback > 18 months.",
                        "expected_investor_impact": "Will flip skeptics who worry about capital efficiency.",
                        "estimated_effort": "Medium",
                        "priority": "P0",
                        "navigation_target": "Data Room"
                    }
                ]
            }, {"input": 400, "output": 800, "latency_ms": 1200}
        return {}, {"input": 0, "output": 0, "latency_ms": 0}


def get_llm_provider() -> BaseLLMProvider:
    """
    Single entry point for obtaining the configured LLM (also a FastAPI dependency).

    - APEX_LLM_MODE=live -> the real provider; requires an API key.
    - APEX_LLM_MODE=test -> deterministic fixtures, only when APP_ENV=test.
    Anything else raises LLMNotConfiguredError (HTTP 503). There is no silent
    fallback to canned output.
    """
    if settings.APEX_LLM_MODE == "live":
        # Phase 2: every live call goes through the provider-agnostic gateway
        # (llm_gateway); Claude by default, routed by central configuration.
        from llm_gateway.config import api_key, resolve_route
        from llm_gateway.gateway import GatewayLLMProvider, build_gateway

        route = resolve_route("default", settings)
        if not api_key(route.provider, settings):
            raise LLMNotConfiguredError(
                f"APEX_LLM_MODE=live but the default provider ({route.provider}) has no API key configured.")
        return GatewayLLMProvider(build_gateway(settings))
    if settings.APEX_LLM_MODE == "test" and settings.APP_ENV == "test":
        return DeterministicTestProvider()
    raise LLMNotConfiguredError(
        "No language model is configured. Set APEX_LLM_MODE=live and provide an API key."
    )
