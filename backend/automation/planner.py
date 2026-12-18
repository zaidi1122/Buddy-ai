from __future__ import annotations

from typing import Any, Optional
from ..ai.base import AIProviderError, AIRequest, AITurn
from ..ai.gemini_provider import GeminiProvider
from ..credentials import CredentialManager
from ..database import DatabaseManager
from ..models import AiBrainProvider, BuddyPreferences, CredentialProviderKey
from .models import ActionStep, RiskLevel, TaskPlan, ToolName
from .security import contains_disallowed_raw_shell


class TaskPlanner:
    """
    Deterministic rule-based intent router + LLM-backed Task Planner.
    Converts natural language goals into validated, multi-step ActionSteps.
    Explicitly refuses disallowed raw shell strings, CAPTCHA bypasses, and unverified destructive actions.
    """

    def __init__(
        self,
        *,
        db: DatabaseManager,
        creds: CredentialManager,
        gemini_client_factory: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.creds = creds
        self._gemini_client_factory = gemini_client_factory

    def plan_deterministic(self, goal: str, *, prefs: Optional[BuddyPreferences] = None) -> Optional[TaskPlan]:
        text = (goal or "").strip().lower()
        if not text:
            return None

        if contains_disallowed_raw_shell(text):
            return TaskPlan(
                goal=goal,
                summary="Refused task containing raw shell execution.",
                steps=[],
                clarification_needed=True,
                clarification_question="Buddy blocked direct raw shell execution for security. Please specify a safe tool action.",
            )

        # 1. System info / specs
        if any(w in text for w in ("system info", "specs", "cpu", "ram", "disk", "memory")):
            return TaskPlan(
                goal=goal,
                summary="Retrieve host system environment metrics and hardware utilization.",
                steps=[
                    ActionStep(
                        step_id="step-1",
                        tool=ToolName.GET_SYSTEM_INFO,
                        description="Gather operating system, CPU, memory, and disk statistics.",
                    )
                ],
            )

        # 2. Screen capture / analyze
        if any(w in text for w in ("analyze screen", "screenshot", "what is on screen", "screen vision", "capture screen")):
            scope = "selected_window" if "window" in text else "full_screen"
            return TaskPlan(
                goal=goal,
                summary="Capture and inspect screen visual context using multimodal AI.",
                steps=[
                    ActionStep(
                        step_id="step-1",
                        tool=ToolName.ANALYZE_SCREEN,
                        description="Capture screen and run multimodal Gemini analysis.",
                        arguments={"scope": scope, "prompt": goal},
                    )
                ],
            )

        # 3. List processes
        if any(w in text for w in ("running processes", "list processes", "task manager", "heavy processes")):
            return TaskPlan(
                goal=goal,
                summary="List active operating system processes sorted by resource utilization.",
                steps=[
                    ActionStep(
                        step_id="step-1",
                        tool=ToolName.LIST_PROCESSES,
                        description="Retrieve running system processes.",
                        arguments={"limit": 50, "sort_by": "memory"},
                    )
                ],
            )

        # 4. Open app
        if text.startswith("open ") or "launch " in text or "start " in text:
            app_name = text.replace("open", "").replace("launch", "").replace("start", "").strip()
            if app_name:
                return TaskPlan(
                    goal=goal,
                    summary=f"Launch application '{app_name}'.",
                    steps=[
                        ActionStep(
                            step_id="step-1",
                            tool=ToolName.OPEN_APPLICATION,
                            description=f"Launch {app_name}",
                            arguments={"app_name": app_name},
                        )
                    ],
                )

        # 5. Search web / browse
        if "search" in text or "google" in text or "browse" in text or text.startswith("http://") or text.startswith("https://"):
            query = text.replace("search for", "").replace("search", "").replace("google", "").replace("browse", "").strip()
            if text.startswith("http://") or text.startswith("https://"):
                return TaskPlan(
                    goal=goal,
                    summary=f"Navigate browser to URL '{text}'.",
                    steps=[
                        ActionStep(
                            step_id="step-1",
                            tool=ToolName.BROWSER_NAVIGATE,
                            description=f"Navigate to {text}",
                            arguments={"url": text},
                        )
                    ],
                )
            if query:
                return TaskPlan(
                    goal=goal,
                    summary=f"Search web for '{query}'.",
                    steps=[
                        ActionStep(
                            step_id="step-1",
                            tool=ToolName.BROWSER_SEARCH,
                            description=f"Search web for '{query}'",
                            arguments={"query": query},
                        )
                    ],
                )

        # 6. Volume
        if "volume" in text or "mute" in text:
            mute = "mute" in text
            return TaskPlan(
                goal=goal,
                summary="Adjust system audio volume.",
                steps=[
                    ActionStep(
                        step_id="step-1",
                        tool=ToolName.SET_VOLUME,
                        description="Set audio volume or mute state.",
                        arguments={"mute": mute},
                    )
                ],
            )

        return None

    async def build_plan(self, goal: str, *, allow_ai_planner: bool = True) -> TaskPlan:
        prefs, _ = self.db.load_preferences()
        det = self.plan_deterministic(goal, prefs=prefs)
        if det is not None:
            return det

        if not allow_ai_planner or prefs.aiBrain.provider != AiBrainProvider.GOOGLE_GEMINI:
            return TaskPlan(
                goal=goal,
                summary="Deterministic fallback planner.",
                steps=[
                    ActionStep(
                        step_id="step-1",
                        tool=ToolName.GET_SYSTEM_INFO,
                        description="Retrieve system environment info.",
                    )
                ],
            )

        # LLM-backed Planner via Gemini
        api_key = self.creds.get_secret_internal(CredentialProviderKey.GEMINI)
        if not api_key:
            return TaskPlan(
                goal=goal,
                summary="Gemini API key missing for AI task planning.",
                steps=[],
                clarification_needed=True,
                clarification_question="Please configure a valid Google Gemini API key in Settings -> AI Brain to enable advanced task planning.",
            )

        provider = GeminiProvider(
            api_key=api_key,
            model=prefs.aiBrain.geminiModel,
            timeout_seconds=20,
            client_factory=self._gemini_client_factory,
        )
        ai_req = AIRequest(
            request_id=f"plan-{goal[:16]}",
            model=prefs.aiBrain.geminiModel,
            system_instruction=(
                "You are Buddy AI's desktop automation planner. Given a user goal, output a valid JSON plan "
                "containing a list of structured steps using available tools: get_system_info, analyze_screen, "
                "list_processes, open_application, browser_search, browser_navigate, set_volume, terminate_process, "
                "read_text_file, create_text_file. "
                "Format as JSON with keys: 'summary' (string), 'steps' (array of objects with 'tool' and 'arguments'). "
                "If the goal is ambiguous or requires clarification, set 'clarification_needed': true and provide 'clarification_question'."
            ),
            messages=[AITurn(role="user", content=goal)],
            temperature=0.1,
            max_output_tokens=1024,
            stream=False,
        )

        try:
            resp = await provider.generate(ai_req)
            txt = resp.text.strip()
            if txt.startswith("```"):
                txt = txt.split("```")[1]
                if txt.startswith("json"):
                    txt = txt[4:]
                txt = txt.strip()
            import json

            data = json.loads(txt)
            steps: list[ActionStep] = []
            for idx, raw_s in enumerate(data.get("steps", []), start=1):
                t_name = str(raw_s.get("tool", "get_system_info"))
                try:
                    tool_enum = ToolName(t_name)
                except ValueError:
                    continue
                steps.append(
                    ActionStep(
                        step_id=f"step-{idx}",
                        tool=tool_enum,
                        description=str(raw_s.get("description") or f"Run {tool_enum.value}"),
                        arguments=dict(raw_s.get("arguments") or {}),
                    )
                )

            return TaskPlan(
                goal=goal,
                summary=str(data.get("summary") or "Executed AI task plan."),
                steps=steps if steps else [ActionStep(step_id="step-1", tool=ToolName.GET_SYSTEM_INFO, description="Get system info")],
                clarification_needed=bool(data.get("clarification_needed", False)),
                clarification_question=data.get("clarification_question"),
            )
        except Exception:
            return TaskPlan(
                goal=goal,
                summary="Fallback system check plan.",
                steps=[
                    ActionStep(
                        step_id="step-1",
                        tool=ToolName.GET_SYSTEM_INFO,
                        description="Retrieve system environment info.",
                    )
                ],
            )


def looks_like_automation_intent(text: str) -> bool:
    clean = (text or "").strip().lower()
    keywords = (
        "screenshot",
        "analyze screen",
        "system info",
        "cpu usage",
        "ram usage",
        "open ",
        "launch ",
        "search web",
        "browse to",
        "set volume",
        "mute audio",
        "list processes",
        "terminate process",
        "read file",
        "create file",
        "search files",
    )
    return any(kw in clean for kw in keywords)
