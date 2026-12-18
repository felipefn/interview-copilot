"""Explicit, invocation-scoped authorization for cloud answer generation."""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from .errors import LLMError


class CloudPermissionError(LLMError):
    pass


def cloud_provider(settings, sharing: CloudSharing | None = None, *, api_key: str | None = None):
    """The generation provider for the selected cloud service."""
    from ..config import ANTHROPIC_PROVIDER

    sharing = sharing if sharing is not None else CloudSharing()
    if settings.generation_provider == ANTHROPIC_PROVIDER:
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider(settings, sharing, api_key=api_key)
    from .openai_provider import OpenAIProvider

    return OpenAIProvider(settings, sharing, api_key=api_key)


@dataclass(frozen=True, slots=True)
class CloudSharing:
    authorized: bool = False
    question: bool = False
    recent_context: bool = False
    technical_evidence: bool = False
    professional_records: bool = False

    def require_question(self) -> None:
        if not self.authorized:
            raise CloudPermissionError("Authorize cloud generation for this practice or permitted session before sending data.")
        if not self.question:
            raise CloudPermissionError("Allow sharing the interpreted question to generate in the cloud.")

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> CloudSharing:
        return cls(args.cloud_authorized, args.share_question, args.share_recent_context,
                   args.share_technical_evidence, args.share_professional_records)


def add_cloud_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cloud-authorized", action="store_true",
                        help="Authorize OpenAI for this practice session or an explicitly permitted use.")
    parser.add_argument("--share-question", action="store_true", help="Share the interpreted question with OpenAI.")
    parser.add_argument("--share-recent-context", action="store_true",
                        help="Share the previous interpreted question and its suggested answer for follow-ups that refer back to it. "
                             "Follow-up answers may be less accurate without it.")
    parser.add_argument("--share-technical-evidence", action="store_true", help="Share selected technical excerpts.")
    parser.add_argument("--share-professional-records", action="store_true", help="Share selected confirmed records.")
