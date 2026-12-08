"""Grounding, Self-Check & Uncertainty Calibration for J.A.R.V.I.S.

Prevents hallucination by verifying that assistant claims correlate with actual
tool outputs and telemetry, stating assumptions, and calibrating uncertainty.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class GroundingReport:
    is_grounded: bool
    confidence: float
    verified_facts: List[str]
    unverified_claims: List[str]
    calibrated_response: str

    @property
    def verified(self) -> bool:
        return self.is_grounded

    @property
    def issues(self) -> List[str]:
        return self.unverified_claims


class GroundingVerifier:
    """Verifies generated responses against executed action outcomes and system observations."""

    ACTION_AFFIRMATION = re.compile(
        r"\b(?:I have|I've|successfully|opened|closed|started|launched|created|deleted|executed)\b",
        re.IGNORECASE,
    )

    def verify_action_response(
        self,
        spoken_response: Optional[str] = None,
        tool_name: Optional[str] = None,
        tool_ok: Optional[bool] = None,
        tool_message: Optional[str] = None,
        verification_data: Optional[Dict[str, Any]] = None,
        *,
        action_name: Optional[str] = None,
        action_args: Optional[Dict[str, Any]] = None,
        action_result: Optional[Dict[str, Any]] = None,
        ui_inspection: Optional[Dict[str, Any]] = None,
        proposed_response: Optional[str] = None,
    ) -> GroundingReport:
        """Cross-check spoken response against actual tool execution results."""
        tool_name = action_name or tool_name
        spoken_response = proposed_response or spoken_response or ""
        if action_result is not None:
            if tool_ok is None:
                tool_ok = bool(action_result.get("ok"))
            if tool_message is None:
                tool_message = action_result.get("message", "")
        if ui_inspection is not None and verification_data is None:
            verification_data = ui_inspection

        verified: List[str] = []
        unverified: List[str] = []

        # If a tool was executed, verify consistency
        if tool_name:
            if tool_ok is False:
                # If tool failed or was cancelled, response must not claim success
                if self.ACTION_AFFIRMATION.search(spoken_response) and "not" not in spoken_response.lower() and "failed" not in spoken_response.lower():
                    unverified.append(f"Model claims completion but {tool_name} returned failure.")
                    calibrated = f"I attempted to execute {tool_name}, but it failed: {tool_message or 'Action was declined or unverified.'}"
                    return GroundingReport(
                        is_grounded=False,
                        confidence=0.40,
                        verified_facts=[],
                        unverified_claims=unverified,
                        calibrated_response=calibrated,
                    )
                verified.append(f"Reported failure accurately for {tool_name}.")
            elif tool_ok is True:
                verified.append(f"Confirmed execution of {tool_name}: {tool_message or 'OK'}")
                if verification_data and "title" in verification_data:
                    verified.append(f"Active surface: {verification_data['title']}")
                    # Check window title discrepancy
                    title = str(verification_data.get("title", "")).lower()
                    expected = ""
                    if action_args and "app_name" in action_args:
                        expected = str(action_args["app_name"]).lower()
                    if expected and expected not in title and title and title != "unknown":
                        unverified.append(f"Active window '{verification_data['title']}' does not match expected '{expected}'.")
                        calibrated = f"{spoken_response.rstrip('. ')}. Note: Currently active window is '{verification_data['title']}'."
                        return GroundingReport(
                            is_grounded=False,
                            confidence=0.60,
                            verified_facts=verified,
                            unverified_claims=unverified,
                            calibrated_response=calibrated,
                        )

        # If model makes ungrounded definitive claims without tools
        if not tool_name and re.search(r"\b(?:I have created|I deleted|I changed your system)\b", spoken_response, re.IGNORECASE):
            unverified.append("Claimed system mutation without running any tool.")
            calibrated = (
                f"{spoken_response.rstrip('. ')}. Note: No desktop automation tool was executed; "
                "please confirm if you would like me to perform this action directly."
            )
            return GroundingReport(
                is_grounded=False,
                confidence=0.50,
                verified_facts=[],
                unverified_claims=unverified,
                calibrated_response=calibrated,
            )

        return GroundingReport(
            is_grounded=True,
            confidence=0.95 if tool_ok is not False else 0.70,
            verified_facts=verified,
            unverified_claims=[],
            calibrated_response=spoken_response,
        )

    def verify_factual_claim(self, claim: str, evidence: List[str]) -> GroundingReport:
        """Cross-check factual claim against local context / memory evidence."""
        joined_evidence = " ".join(evidence).lower()
        words = re.findall(r"\b[a-zA-Z0-9_\-\.]{4,}\b", claim.lower())
        stopwords = {"this", "that", "with", "from", "have", "been", "were", "what", "then", "also", "your", "system"}
        salient_words = [w for w in words if w not in stopwords]

        if not salient_words:
            return GroundingReport(
                is_grounded=True,
                confidence=0.9,
                verified_facts=["Trivial claim"],
                unverified_claims=[],
                calibrated_response=claim,
            )

        grounded_count = sum(1 for w in salient_words if w in joined_evidence)
        ratio = grounded_count / len(salient_words) if salient_words else 1.0

        if ratio >= 0.40:
            return GroundingReport(
                is_grounded=True,
                confidence=round(0.7 + 0.3 * ratio, 2),
                verified_facts=[f"Supported by evidence ({grounded_count}/{len(salient_words)} keywords)"],
                unverified_claims=[],
                calibrated_response=claim,
            )
        else:
            unverified = [f"Unsupported claims in statement ({grounded_count}/{len(salient_words)} tokens evidenced)"]
            calibrated = f"{claim.rstrip('. ')} (Uncertain: not directly verified in recent local context)."
            return GroundingReport(
                is_grounded=False,
                confidence=round(ratio, 2),
                verified_facts=[],
                unverified_claims=unverified,
                calibrated_response=calibrated,
            )

    def calibrate_uncertainty(self, text: str, missing_info: Optional[str] = None) -> str:
        """Express explicit calibration when missing parameters or context."""
        if not missing_info:
            return text
        prefix = f"Assuming {missing_info}, "
        return prefix + text[0].lower() + text[1:]
