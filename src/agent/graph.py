"""The AutoAnalyst LangGraph state machine - three selectable patterns.

Patterns (same tools, same state, same caps - only the control flow differs):

  react          START -> planner -> (tool_executor -> planner)* -> synthesiser -> END
  react+reflect  ... -> synthesiser -> reflection -> {planner (retry) | END}      [default]
  plan-execute   START -> plan -> execute -> (tool_executor -> execute)* -> synthesiser -> END

Guardrails (all patterns): iteration cap, cost cap (checked BEFORE each LLM call), and a
human-in-the-loop interrupt on any SQL longer than MAX_SQL_CHARS. react+reflect adds a reflection
cap. Inject `llm` / `reflector` for offline tests or cached-response eval.
"""
from __future__ import annotations

import operator
import re
from typing import Annotated, Literal, TypedDict

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from src.agent.prompts import REFLECTION_SYSTEM_PROMPT, build_system_prompt
from src.tools import describe_table, execute_sql, finalize_answer, get_langchain_tools, list_tables

# --- configuration ---------------------------------------------------------
PLANNER_MODEL = "claude-haiku-4-5"
REFLECTION_MODEL = "claude-sonnet-4-6"
MAX_ITERATIONS = 12
MAX_COST_USD = 0.50
MAX_REFLECTIONS = 2
MAX_SQL_CHARS = 5000

PRICE_INPUT_PER_TOKEN = 1.00 / 1_000_000
PRICE_OUTPUT_PER_TOKEN = 5.00 / 1_000_000
SONNET_PRICE_INPUT = 3.00 / 1_000_000
SONNET_PRICE_OUTPUT = 15.00 / 1_000_000

RUN_CONFIG = {"recursion_limit": 60}

PATTERNS = ["react", "react+reflect", "plan-execute"]
DEFAULT_PATTERN = "react+reflect"  # best all-round; confirm/override with the A/B in evals/results/

_TOOL_FUNCS = {
    "list_tables": list_tables,
    "describe_table": describe_table,
    "execute_sql": execute_sql,
    "finalize_answer": finalize_answer,
}


class ReflectionVerdict(BaseModel):
    verdict: Literal["accept", "retry", "abort"] = Field(
        description="accept = correct/complete/grounded; retry = fixable, give a critique; "
                    "abort = unanswerable from this DB.")
    critique: str = Field(description="1-3 sentence, specific, actionable critique.")


class AgentState(TypedDict):
    question: str
    messages: Annotated[list, operator.add]
    sql_history: Annotated[list, operator.add]
    iteration_count: int
    total_cost_usd: Annotated[float, operator.add]
    final_answer: str
    confidence: str
    aborted: bool
    abort_reason: str
    reflection_count: int
    reflection_verdict: str
    reflection_critique: str
    plan: list            # plan-execute only
    step_index: int       # plan-execute only


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(b.get("text", "") for b in content if isinstance(b, dict))
    return str(content)


def _last_text(state: AgentState) -> str:
    for msg in reversed(state["messages"]):
        if isinstance(msg, AIMessage):
            txt = _content_text(msg.content).strip()
            if txt:
                return txt
    return ""


def _parse_plan(text: str) -> list:
    steps = []
    for line in _content_text(text).splitlines():
        m = re.match(r"\s*\d+[.)]\s+(.*)", line)
        if m and m.group(1).strip():
            steps.append(m.group(1).strip())
    return steps


def estimate_cost(message: AIMessage, price_in: float, price_out: float) -> float:
    usage = getattr(message, "usage_metadata", None) or {}
    return usage.get("input_tokens", 0) * price_in + usage.get("output_tokens", 0) * price_out


def build_graph(
    pattern: str = DEFAULT_PATTERN,
    model: str = PLANNER_MODEL,
    reflection_model: str = REFLECTION_MODEL,
    max_iterations: int = MAX_ITERATIONS,
    max_cost_usd: float = MAX_COST_USD,
    max_reflections: int = MAX_REFLECTIONS,
    checkpointer=None,
    llm=None,
    reflector=None,
):
    """Construct and compile the AutoAnalyst graph for the chosen pattern."""
    if pattern not in PATTERNS:
        raise ValueError(f"unknown pattern '{pattern}'. Choose from {PATTERNS}.")
    if llm is None:
        llm = ChatAnthropic(model=model, max_tokens=2048).bind_tools(get_langchain_tools())
    if reflector is None and pattern == "react+reflect":
        reflector = ChatAnthropic(model=reflection_model, max_tokens=1024).with_structured_output(
            ReflectionVerdict, include_raw=True)
    system_prompt = build_system_prompt()

    def _over_budget(state):
        nxt = state["iteration_count"] + 1
        if nxt > max_iterations:
            return nxt, f"iteration cap ({max_iterations} steps)"
        if state["total_cost_usd"] >= max_cost_usd:
            return nxt, f"cost cap (${max_cost_usd:.2f})"
        return nxt, None

    # --- shared nodes ------------------------------------------------------
    def tool_executor_node(state: AgentState) -> dict:
        last = state["messages"][-1]
        tool_messages, new_sql = [], []
        for call in last.tool_calls:
            name, args, call_id = call["name"], call["args"], call["id"]
            if name == "execute_sql" and len(args.get("query", "")) > MAX_SQL_CHARS:
                decision = interrupt({"action": "approve_long_sql", "length": len(args["query"]),
                                      "preview": args["query"][:300]})
                if str(decision).strip().lower() not in ("approve", "approved", "yes", "y"):
                    tool_messages.append(ToolMessage(
                        content=f"REJECTED by human reviewer: query of {len(args['query'])} chars "
                                f"was not approved.", tool_call_id=call_id))
                    continue
            func = _TOOL_FUNCS.get(name)
            result = func(**args) if func else f"ERROR: unknown tool '{name}'."
            if name == "execute_sql":
                new_sql.append(args.get("query", ""))
            tool_messages.append(ToolMessage(content=str(result), tool_call_id=call_id))
        out: dict = {"messages": tool_messages}
        if new_sql:
            out["sql_history"] = new_sql
        return out

    def synthesiser_node(state: AgentState) -> dict:
        if state.get("aborted"):
            best = _last_text(state) or "No answer was produced before the run was stopped."
            return {"final_answer": f"[ABORTED] {state.get('abort_reason', '')}\n\n"
                                    f"Best effort so far: {best}", "confidence": "low"}
        last = state["messages"][-1]
        for call in getattr(last, "tool_calls", []) or []:
            if call["name"] == "finalize_answer":
                return {"final_answer": call["args"].get("answer", ""),
                        "confidence": call["args"].get("confidence", "unknown"),
                        "messages": [ToolMessage(content="Final answer recorded.",
                                                 tool_call_id=call["id"])]}
        return {"final_answer": _last_text(state) or "(no answer produced)", "confidence": "unknown"}

    # --- react / react+reflect nodes --------------------------------------
    def planner_node(state: AgentState) -> dict:
        nxt, reason = _over_budget(state)
        if reason:
            return {"iteration_count": nxt, "aborted": True,
                    "abort_reason": f"Exceeded {reason} before finishing."}
        response = llm.invoke([SystemMessage(content=system_prompt)] + state["messages"])
        return {"messages": [response], "iteration_count": nxt,
                "total_cost_usd": estimate_cost(response, PRICE_INPUT_PER_TOKEN, PRICE_OUTPUT_PER_TOKEN)}

    def reflection_node(state: AgentState) -> dict:
        count = state.get("reflection_count", 0) + 1
        sql_trace = "\n".join(f"-- query {i + 1}\n{q}" for i, q in enumerate(state["sql_history"])) \
            or "(no SQL executed)"
        review = [SystemMessage(content=REFLECTION_SYSTEM_PROMPT),
                  HumanMessage(content=f"QUESTION:\n{state['question']}\n\nSQL EXECUTED:\n{sql_trace}\n\n"
                                       f"DRAFT ANSWER:\n{state['final_answer']}\n\nReturn your verdict.")]
        raw = reflector.invoke(review)
        parsed: ReflectionVerdict = raw["parsed"]
        cost = estimate_cost(raw["raw"], SONNET_PRICE_INPUT, SONNET_PRICE_OUTPUT)
        update: dict = {"reflection_count": count, "reflection_verdict": parsed.verdict,
                        "reflection_critique": parsed.critique, "total_cost_usd": cost}
        if parsed.verdict == "retry" and count < max_reflections:
            update["messages"] = [HumanMessage(
                content=f"REVIEWER FEEDBACK (revise your investigation and re-answer): {parsed.critique}")]
        elif parsed.verdict == "abort":
            update["final_answer"] = (f"[REFLECTION: ABORT] {parsed.critique}\n\n"
                                      f"Draft answer was: {state['final_answer']}")
            update["confidence"] = "low"
        elif parsed.verdict == "retry":
            update["final_answer"] = (f"{state['final_answer']}\n\n[note: shipped after {count} "
                                      f"reflection round(s); reviewer still flagged: {parsed.critique}]")
        return update

    # --- plan-execute nodes -----------------------------------------------
    def plan_node(state: AgentState) -> dict:
        nxt, reason = _over_budget(state)
        if reason:
            return {"iteration_count": nxt, "aborted": True, "plan": [], "step_index": 0,
                    "abort_reason": f"Exceeded {reason} before planning."}
        directive = HumanMessage(content=(
            "Before doing anything, write a concise numbered PLAN (2-5 steps) of the SQL "
            "investigation needed to answer the question. The final step must state the answer "
            "citing figures. Output ONLY the numbered list; do not call tools yet."))
        resp = llm.invoke([SystemMessage(content=system_prompt)] + state["messages"] + [directive])
        plan_text = _content_text(resp.content)
        # The planning turn must NOT leave tool calls in the history: plan -> execute is an
        # unconditional edge (it never visits tool_executor), so a tool_use here would never get a
        # tool_result and the next LLM call would 400. We only need the plan TEXT, so store a clean,
        # text-only message regardless of what the model emitted.
        plan_msg = AIMessage(content=plan_text or "(no plan produced)")
        return {"messages": [directive, plan_msg], "plan": _parse_plan(plan_text), "step_index": 0,
                "iteration_count": nxt,
                "total_cost_usd": estimate_cost(resp, PRICE_INPUT_PER_TOKEN, PRICE_OUTPUT_PER_TOKEN)}

    def execute_node(state: AgentState) -> dict:
        nxt, reason = _over_budget(state)
        if reason:
            return {"iteration_count": nxt, "aborted": True,
                    "abort_reason": f"Exceeded {reason} mid-execution."}
        plan, i = state["plan"], state["step_index"]
        step = plan[i] if i < len(plan) else "State the final answer, citing the figures you found."
        directive = HumanMessage(content=(
            f"Now execute step {i + 1} of {max(len(plan), 1)}: {step}\n"
            "Use execute_sql / describe_table as needed. When this step is complete, state its "
            "result in plain text WITHOUT calling a tool."))
        resp = llm.invoke([SystemMessage(content=system_prompt)] + state["messages"] + [directive])
        out = {"messages": [directive, resp], "iteration_count": nxt,
               "total_cost_usd": estimate_cost(resp, PRICE_INPUT_PER_TOKEN, PRICE_OUTPUT_PER_TOKEN)}
        if not getattr(resp, "tool_calls", None):   # step produced a textual result -> advance
            out["step_index"] = i + 1
        return out

    # --- routing -----------------------------------------------------------
    def route_after_planner(state):
        if state.get("aborted"):
            return "synthesiser"
        tcs = getattr(state["messages"][-1], "tool_calls", None)
        if not tcs or any(c["name"] == "finalize_answer" for c in tcs):
            return "synthesiser"
        return "tool_executor"

    def route_after_synthesiser(state):
        return END if state.get("aborted") else "reflection"

    def route_after_reflection(state):
        if state["reflection_verdict"] == "retry" and state["reflection_count"] < max_reflections:
            return "planner"
        return END

    def route_after_execute(state):
        if state.get("aborted"):
            return "synthesiser"
        if getattr(state["messages"][-1], "tool_calls", None):
            return "tool_executor"
        if state["step_index"] >= len(state["plan"]):
            return "synthesiser"
        return "execute"

    # --- assembly ----------------------------------------------------------
    b = StateGraph(AgentState)
    b.add_node("tool_executor", tool_executor_node)
    b.add_node("synthesiser", synthesiser_node)

    if pattern == "plan-execute":
        b.add_node("plan", plan_node)
        b.add_node("execute", execute_node)
        b.add_edge(START, "plan")
        b.add_edge("plan", "execute")
        b.add_conditional_edges("execute", route_after_execute,
                                {"tool_executor": "tool_executor", "execute": "execute",
                                 "synthesiser": "synthesiser"})
        b.add_edge("tool_executor", "execute")
        b.add_edge("synthesiser", END)
    else:
        b.add_node("planner", planner_node)
        b.add_edge(START, "planner")
        b.add_conditional_edges("planner", route_after_planner,
                                {"tool_executor": "tool_executor", "synthesiser": "synthesiser"})
        b.add_edge("tool_executor", "planner")
        if pattern == "react":
            b.add_edge("synthesiser", END)
        else:  # react+reflect
            b.add_node("reflection", reflection_node)
            b.add_conditional_edges("synthesiser", route_after_synthesiser,
                                    {"reflection": "reflection", END: END})
            b.add_conditional_edges("reflection", route_after_reflection,
                                    {"planner": "planner", END: END})
    return b.compile(checkpointer=checkpointer)


def initial_state(question: str) -> dict:
    return {
        "question": question,
        "messages": [HumanMessage(content=question)],
        "sql_history": [], "iteration_count": 0, "total_cost_usd": 0.0,
        "final_answer": "", "confidence": "", "aborted": False, "abort_reason": "",
        "reflection_count": 0, "reflection_verdict": "", "reflection_critique": "",
        "plan": [], "step_index": 0,
    }
