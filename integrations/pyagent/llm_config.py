"""
llm_config.py — reuse pyagent's config.yaml for the LLM backend.

We deliberately avoid a hard PyYAML dependency: if it's installed we use it,
otherwise we fall back to a tiny parser that reads just the top-level `llm:`
block (base_url / api_key / model). Either way you get an LLMClient.
"""
from __future__ import annotations

import os
from typing import Optional

from pyagent.llm import LLMClient


def _find_config(explicit: Optional[str]) -> str:
    if explicit:
        return explicit
    env = os.environ.get("PYAGENT_CONFIG")
    if env:
        return env
    # default: the pyagent repo sitting next to v_project
    guess = "/Users/bytedance/workspace/pyagent/config.yaml"
    if os.path.exists(guess):
        return guess
    raise FileNotFoundError(
        "config.yaml not found; pass config_path= or set PYAGENT_CONFIG"
    )


def _parse_llm_block(path: str) -> dict:
    try:
        import yaml  # type: ignore

        with open(path, "r", encoding="utf-8") as f:
            return (yaml.safe_load(f) or {}).get("llm", {})
    except ImportError:
        pass

    # minimal fallback: read the `llm:` block's indented key: "value" lines
    out: dict = {}
    in_block = False
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("llm:"):
                in_block = True
                continue
            if in_block:
                if line.strip() == "" or not line[:1].isspace():
                    if line.strip() and not line[:1].isspace():
                        break  # next top-level key
                    continue
                if ":" in line:
                    k, _, v = line.strip().partition(":")
                    out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load_llm(config_path: Optional[str] = None) -> LLMClient:
    path = _find_config(config_path)
    llm = _parse_llm_block(path)
    missing = [k for k in ("base_url", "api_key", "model") if not llm.get(k)]
    if missing:
        raise ValueError(f"config.yaml llm block missing keys: {missing}")
    return LLMClient(base_url=llm["base_url"], api_key=llm["api_key"], model=llm["model"])
