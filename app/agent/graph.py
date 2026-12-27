from decimal import Decimal

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .rules import evaluate
from .state import AgentState
from .tools import Tools


def build_graph(tools: Tools, checkpointer, auto_limit: Decimal):
    def consult(state: AgentState):
        inv = state["invoice"]
        budget = tools.get_budget(inv["company_id"], inv["area"])
        available = budget["available"] if isinstance(budget, dict) else budget
        dup_result = tools.check_duplicate_invoice(inv)
        if isinstance(dup_result, dict):
            is_duplicate = bool(dup_result["is_duplicate"])
            duplicate_match = dup_result.get("match")
        else:
            is_duplicate = bool(dup_result)
            duplicate_match = None
        return {
            "available_budget": str(available),
            "is_duplicate": is_duplicate,
            "duplicate_match": duplicate_match,
        }

    def check_rules(state: AgentState):
        reasons = evaluate(state["invoice"], Decimal(state["available_budget"]),
                           state["is_duplicate"], auto_limit)
        return {"reasons": reasons, "decision": "PENDING" if reasons else "APPROVED"}

    # Nodo separado del interrupt: al reanudar, el nodo pausado se vuelve a ejecutar.
    def request_approval(state: AgentState, config: RunnableConfig):
        tools.create_approval_request(
            config.get("configurable", {}).get("thread_id", ""),
            state["invoice"],
            state["reasons"],
        )
        return {}

    def human_review(state: AgentState):
        answer = interrupt({"invoice": state["invoice"], "reasons": state["reasons"]})
        approved = answer.get("approved") is True  # "false" como texto no aprueba
        return {
            "decision": "APPROVED" if approved else "REJECTED",
            "reviewer_comment": answer.get("comment", ""),
        }

    g = StateGraph(AgentState)
    g.add_node("consult", consult)
    g.add_node("check_rules", check_rules)
    g.add_node("request_approval", request_approval)
    g.add_node("human_review", human_review)
    g.add_edge(START, "consult")
    g.add_edge("consult", "check_rules")
    g.add_conditional_edges(
        "check_rules",
        lambda s: "request_approval" if s["reasons"] else END,
        ["request_approval", END],
    )
    g.add_edge("request_approval", "human_review")
    g.add_edge("human_review", END)
    return g.compile(checkpointer=checkpointer)
