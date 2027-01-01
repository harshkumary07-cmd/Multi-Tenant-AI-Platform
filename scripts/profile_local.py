"""Dedicated, otherwise idle localhost Ollama. Never pull tags or call cloud endpoints."""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx


def profile(model, schema=False):
    with httpx.Client(base_url="http://127.0.0.1:11434", timeout=90, trust_env=False) as client:

        def resident():
            return client.get("/api/ps").raise_for_status().json()["models"]

        if resident():
            raise RuntimeError("Use an idle local server")
        tags = client.get("/api/tags").raise_for_status().json()["models"]
        if not any(
            m["name"] == model and not m.get("remote_model") and not m.get("remote_host")
            for m in tags
        ):
            raise ValueError("Missing local model")

        def ask(negative):
            prompt = (
                "Solar voltage is 18 V. Return JSON with only values, an array of exact answers including units or [] if absent. What is Solar "
                + ("mass?" if negative else "voltage?")
            )
            body = dict(
                model=model,
                stream=True,
                format={
                    "type": "object",
                    "required": ["values"],
                    "additionalProperties": False,
                    "properties": {"values": {"type": "array", "items": {"type": "string"}}},
                }
                if schema
                else "json",
                messages=[dict(role="user", content=prompt)],
                options=dict(temperature=0, seed=37, num_ctx=2048, num_predict=96),
            )
            t = time.perf_counter()
            first = None
            text = ""
            with client.stream("POST", "/api/chat", json=body) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    d = json.loads(line)
                    part = d["message"]["content"]
                    if part and first is None:
                        first = round(1000 * (time.perf_counter() - t), 2)
                    text += part
            elapsed = time.perf_counter() - t
            try:
                result = json.loads(text)
            except ValueError:
                result = None
            valid = (
                isinstance(result, dict)
                and set(result) == {"values"}
                and isinstance(result["values"], list)
                and all(isinstance(v, str) for v in result["values"])
            )
            return dict(
                negative=negative,
                ms=round(1000 * elapsed, 2),
                first=first,
                load=round(d["load_duration"] / 1e6, 2),
                tps=round(d["eval_count"] * 1e9 / d["eval_duration"], 2),
                valid=valid,
                exact=valid and result["values"] == ([] if negative else ["18 V"]),
            )

        for cycle in range(2):
            if resident():
                raise RuntimeError("Model still resident")
            try:
                print(model, cycle, "cold", ask(False), flush=True)
                print(
                    "resident MiB",
                    [(round(m["size"] / 2**20), round(m["size_vram"] / 2**20)) for m in resident()],
                )
                print("warm", ask(False), ask(True))
                with ThreadPoolExecutor(2) as pool:
                    print("parallel", list(pool.map(ask, [False, True])), flush=True)
            finally:
                client.post(
                    "/api/generate", json=dict(model=model, keep_alive=0)
                ).raise_for_status()
                for _ in range(30):
                    if not resident():
                        break
                    time.sleep(0.5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=["tinyllama:latest", "mistral:latest", "llama3:latest"])
    parser.add_argument("--schema", action="store_true")
    args = parser.parse_args()
    profile(args.model, args.schema)
