"""LangGraph wiring for the Onboarding Agent."""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from . import nodes
from .nodes import AgentState

FLOW = ["receive", "profile_lookup", "decompose", "delegate", "aggregate", "synthesize", "validate", "execute"]


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    for name in FLOW:
        g.add_node(name, getattr(nodes, name))
    g.add_edge(START, FLOW[0])
    for a, b in zip(FLOW, FLOW[1:]):
        g.add_edge(a, b)
    g.add_edge(FLOW[-1], END)
    return g.compile(checkpointer=checkpointer)
