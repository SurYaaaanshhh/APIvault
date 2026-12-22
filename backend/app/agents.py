from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, StateGraph


class AgentState(TypedDict, total=False):
    requirement: str
    endpoint: str
    context: str
    sources: list[dict[str, Any]]
    plan: dict[str, Any]
    test_cases: list[dict[str, Any]]
    approved: bool
    execution_results: list[dict[str, Any]]
    report: dict[str, Any]
    checkpoint: int
    error: str | None


def build_test_agent_graph() -> Any:
    async def planner(state: AgentState) -> AgentState:
        requirement = state["requirement"].strip()[:10000]
        return {
            **state,
            "plan": {
                "objective": requirement,
                "steps": [
                    "retrieve_documentation",
                    "generate_test_cases",
                    "await_human_approval",
                    "execute_approved_tests",
                    "validate_results",
                    "generate_report",
                ],
            },
            "checkpoint": 1,
        }

    async def documentation(state: AgentState) -> AgentState:
        return {
            **state,
            "context": state.get("context", "")[:12000],
            "checkpoint": 2,
        }

    async def test_generation(state: AgentState) -> AgentState:
        return {
            **state,
            "test_cases": state.get("test_cases", [])[:100],
            "checkpoint": 3,
        }

    async def approval_gate(state: AgentState) -> AgentState:
        return {
            **state,
            "checkpoint": 4,
            "approved": bool(state.get("approved", False)),
        }

    async def execution(state: AgentState) -> AgentState:
        if not state.get("approved"):
            return {**state, "checkpoint": 4, "execution_results": []}
        return {
            **state,
            "execution_results": state.get("execution_results", [])[:100],
            "checkpoint": 5,
        }

    async def validation(state: AgentState) -> AgentState:
        results = state.get("execution_results", [])
        passed = sum(1 for result in results if result.get("passed"))
        failed = len(results) - passed
        return {
            **state,
            "report": {
                "total": len(results),
                "passed": passed,
                "failed": failed,
                "success_percentage": round((passed / len(results) * 100) if results else 0, 2),
            },
            "checkpoint": 6,
        }

    graph = StateGraph(AgentState)
    graph.add_node("planner", planner)
    graph.add_node("documentation", documentation)
    graph.add_node("test_generation", test_generation)
    graph.add_node("approval_gate", approval_gate)
    graph.add_node("execution", execution)
    graph.add_node("validation", validation)
    graph.set_entry_point("planner")
    graph.add_edge("planner", "documentation")
    graph.add_edge("documentation", "test_generation")
    graph.add_edge("test_generation", "approval_gate")
    graph.add_edge("approval_gate", "execution")
    graph.add_edge("execution", "validation")
    graph.add_edge("validation", END)
    return graph.compile(checkpointer=InMemorySaver())
