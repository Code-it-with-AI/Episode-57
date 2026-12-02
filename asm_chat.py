#!/usr/bin/env python3
"""asm-chat: a small terminal chat client for an OpenAI-compatible endpoint.

Made for the llm.asm server (Qwen3-0.6B, stateless, no tools, 4096-token
context), but works with any /v1/chat/completions server. Standard library
only: copy this one file to any machine with Python 3.8+.

Settings (flag > environment variable > default):
  --url       ASM_LLM_URL        http://localhost:8081/v1
  --key       ASM_LLM_API_KEY    (else read from --key-file)
  --key-file  ASM_LLM_KEY_FILE   ~/.asm-llm/api-key
  --model     ASM_LLM_MODEL      (empty: the server's only model)
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

DEFAULT_URL = "http://localhost:8081/v1"
DEFAULT_KEY_FILE = os.path.join("~", ".asm-llm", "api-key")
DEFAULT_SYSTEM = "You are a helpful, concise assistant."

# Rough budget for the history we send. The server counts real tokens and
# answers 400 context_length_exceeded when a prompt does not fit; we then
# drop the oldest turn and retry, so this only has to be a sensible guess.
CHARS_PER_TOKEN = 3.5

DIM, CYAN, YELLOW, RED, RESET = "\033[2m", "\033[36m", "\033[33m", "\033[31m", "\033[0m"

HELP = """Commands:
  /clear            start a new conversation (keeps the system prompt)
  /think, /nothink  turn Qwen3 reasoning (<think>...</think>) on or off
  /system TEXT      set the system prompt and start a new conversation
  /temp X           sampling temperature, 0 = greedy (default 0.7)
  /tokens N         max tokens per reply (default 512)
  /history          show how many turns are kept
  /help             this help
  /quit, /exit      leave (Ctrl-D / Ctrl-Z Enter also work)
Ctrl-C while the model is answering stops that answer."""


class ContextFull(Exception):
    pass


def setup_console():
    if os.name == "nt":
        os.system("")  # turn on ANSI colour handling in the Windows console
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def read_key(args):
    if args.key:
        return args.key.strip()
    path = os.path.expanduser(args.key_file)
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def request(url, key, body=None, timeout=600):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data else "GET")
    return urllib.request.urlopen(req, timeout=timeout)


def api_error(e):
    """Turn an HTTPError into (code, message)."""
    try:
        err = json.loads(e.read().decode("utf-8", "replace")).get("error", {})
        return err.get("code") or str(e.code), err.get("message") or str(e)
    except Exception:
        return str(e.code), str(e)


def stream_reply(args, key, messages, think, temperature, max_tokens):
    """Send the conversation, print the answer as it streams, return its text."""
    body = {
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": max_tokens,
        "temperature": temperature,
        "think": think,
    }
    if args.model:
        body["model"] = args.model
    try:
        resp = request(args.url.rstrip("/") + "/chat/completions", key, body)
    except urllib.error.HTTPError as e:
        code, msg = api_error(e)
        if code == "context_length_exceeded":
            raise ContextFull(msg)
        raise RuntimeError(f"server said {e.code}: {msg}")

    parts, usage, finish = [], None, None
    start = time.time()
    first = None
    with resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            chunk = json.loads(payload)
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices", []):
                finish = choice.get("finish_reason") or finish
                text = (choice.get("delta") or {}).get("content")
                if not text:
                    continue
                if first is None:
                    first = time.time()
                parts.append(text)
                # reasoning is shown dimmed: the terminal keeps DIM until RESET
                sys.stdout.write(text.replace("<think>", DIM + "<think>")
                                     .replace("</think>", "</think>" + RESET))
                sys.stdout.flush()
    sys.stdout.write(RESET + "\n")

    if args.stats and usage:
        gen = usage.get("completion_tokens", 0)
        span = time.time() - (first or start)
        rate = f", {gen / span:.1f} tok/s" if span > 0 and gen > 1 else ""
        print(f"{DIM}[{usage.get('prompt_tokens', '?')} prompt + {gen} reply tokens"
              f"{rate}, {time.time() - start:.1f}s]{RESET}")
    if finish == "length":
        print(f"{YELLOW}(reply cut at the token limit; /tokens N raises it){RESET}")
    return "".join(parts)


def trim(history, budget_chars):
    """Keep the newest turns whose text fits the budget (whole user+assistant pairs)."""
    kept, size = [], 0
    for msg in reversed(history):
        size += len(msg["content"])
        if size > budget_chars and kept:
            break
        kept.append(msg)
    kept.reverse()
    while kept and kept[0]["role"] != "user":  # never start mid-pair
        kept.pop(0)
    return kept


def main():
    ap = argparse.ArgumentParser(description="Chat with an OpenAI-compatible endpoint.")
    ap.add_argument("--url", default=os.environ.get("ASM_LLM_URL", DEFAULT_URL))
    ap.add_argument("--key", default=os.environ.get("ASM_LLM_API_KEY", ""))
    ap.add_argument("--key-file", default=os.environ.get("ASM_LLM_KEY_FILE", DEFAULT_KEY_FILE))
    ap.add_argument("--model", default=os.environ.get("ASM_LLM_MODEL", ""))
    ap.add_argument("--system", default=DEFAULT_SYSTEM)
    ap.add_argument("--context", type=int, default=4096, help="server context in tokens")
    ap.add_argument("--temp", type=float, default=0.7)
    ap.add_argument("--tokens", type=int, default=512)
    ap.add_argument("--think", action="store_true", help="start with reasoning on")
    ap.add_argument("--no-stats", dest="stats", action="store_false")
    ap.add_argument("-p", "--prompt", help="ask one question, print the answer, exit")
    args = ap.parse_args()
    setup_console()

    key = read_key(args)
    try:
        with request(args.url.rstrip("/") + "/models", key, timeout=10) as r:
            models = [m["id"] for m in json.load(r).get("data", [])]
    except urllib.error.HTTPError as e:
        hint = " (check the API key)" if e.code == 401 else ""
        sys.exit(f"{RED}cannot use {args.url}: HTTP {e.code}{hint}{RESET}")
    except (urllib.error.URLError, OSError) as e:
        sys.exit(f"{RED}cannot reach {args.url}: {getattr(e, 'reason', e)}{RESET}")

    system, history = args.system, []
    think, temperature, max_tokens = args.think, args.temp, args.tokens

    def ask(text):
        """One user turn: trim to fit, retry by dropping old turns if the server says it is too long."""
        nonlocal history
        budget = int((args.context - max_tokens - 64) * CHARS_PER_TOKEN) - len(system)
        history = trim(history, max(budget, 0))
        while True:
            msgs = ([{"role": "system", "content": system}] if system else []) + history + \
                   [{"role": "user", "content": text}]
            try:
                return stream_reply(args, key, msgs, think, temperature, max_tokens)
            except ContextFull as e:
                if len(history) < 2:
                    print(f"{RED}{e}{RESET}")
                    return None
                history = history[2:]
                print(f"{DIM}[context full: dropped the oldest turn]{RESET}")

    if args.prompt:
        answer = ask(args.prompt)
        sys.exit(0 if answer is not None else 1)

    print(f"{CYAN}asm-chat{RESET} -> {args.url}  model: {', '.join(models) or '?'}  "
          f"think: {'on' if think else 'off'}   /help for commands")
    while True:
        try:
            text = input(f"{CYAN}you>{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text.startswith("/"):
            cmd, _, arg = text.partition(" ")
            cmd, arg = cmd.lower(), arg.strip()
            if cmd in ("/quit", "/exit"):
                break
            elif cmd == "/help":
                print(HELP)
            elif cmd in ("/clear", "/new", "/reset"):
                history = []
                print(f"{DIM}[new conversation]{RESET}")
            elif cmd == "/think":
                think = True
                print(f"{DIM}[reasoning on]{RESET}")
            elif cmd == "/nothink":
                think = False
                print(f"{DIM}[reasoning off]{RESET}")
            elif cmd == "/system":
                system, history = arg, []
                print(f"{DIM}[system prompt {'set' if arg else 'cleared'}; new conversation]{RESET}")
            elif cmd == "/temp":
                try:
                    temperature = min(max(float(arg), 0.0), 2.0)
                    print(f"{DIM}[temperature {temperature}]{RESET}")
                except ValueError:
                    print("usage: /temp 0.7")
            elif cmd == "/tokens":
                try:
                    max_tokens = min(max(int(arg), 1), 8192)
                    print(f"{DIM}[max {max_tokens} tokens per reply]{RESET}")
                except ValueError:
                    print("usage: /tokens 512")
            elif cmd == "/history":
                print(f"{DIM}[{len(history) // 2} turns kept]{RESET}")
            else:
                print(f"unknown command {cmd}; /help lists them")
            continue

        print(f"{YELLOW}llm>{RESET} ", end="", flush=True)
        try:
            answer = ask(text)
        except KeyboardInterrupt:
            print(f"{RESET}\n{DIM}[stopped; this turn is not kept]{RESET}")
            continue
        except (RuntimeError, urllib.error.URLError, OSError) as e:
            print(f"{RESET}\n{RED}{e}{RESET}")
            continue
        if answer is not None:
            history += [{"role": "user", "content": text},
                        {"role": "assistant", "content": answer}]


if __name__ == "__main__":
    main()
