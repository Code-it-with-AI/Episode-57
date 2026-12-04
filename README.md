# Episode-57: An LLM with no operating system

Rocky tries out llm.asm, an LLM written in pure x86-64 assembly that can boot straight from a USB stick

📺 YouTube video: TBD

🏠 Code it with AI Home Page: https://codeitwithai.com

## The goal

[llm.asm](https://github.com/alesha-pro/llm.asm) runs Qwen3-0.6B using nothing but hand-written x86-64 assembly. No Python, no PyTorch, no C, no libc. One version is a normal Linux program (about 26 KB). Another is a complete bootable "operating system" (about 32 KB) that does nothing except load the model and chat with you.

I wanted to find out:

- Can I boot it from a USB stick on a normal desktop PC?
- Can I use it from other machines, ideally through an OpenAI-compatible endpoint?
- How much faster is "bare metal" than running it the normal way?

| Component | Detail |
|---|---|
| CPU | AMD Ryzen 9 5900X, 12 cores / 24 threads (AVX2, FMA, F16C) |
| RAM | 64 GB DDR4 (4 × 16 GB G.Skill F4-3200C16), running at 2666 |
| GPU | NVIDIA RTX 5080 (not used: llm.asm is CPU only) |
| Motherboard | Gigabyte B550 AORUS PRO AC |
| OS | Windows 11, with WSL2 (Ubuntu 24.04) and Docker Desktop |

All testing was done in December 2026, using Claude Code to do the building, testing and benchmarking.

## The short answer

- **Yes, it builds into a bootable USB image**, and that image boots and chats in a VM under both BIOS and UEFI. I haven't booted it on the real PC yet. Modern NVIDIA cards need some firmware changes first (see below).
- **The bootable version has no networking at all.** No network card drivers, no TCP/IP, no HTTP. You talk to it with a keyboard and screen, or a serial port. For an API you need a fork of the project that adds an HTTP server, and that runs on Linux.
- **The OpenAI endpoint works, but it's not useful for coding agents.** The server doesn't support tool calls, and the context is small (4096 tokens). opencode only works with it as a plain chat agent.
- **Bare metal isn't much faster on this PC.** Generating text is limited by memory bandwidth, not by the operating system. Once tuned, the Docker server ran at the same 44 tokens/s as the bare-metal kernel in a VM. Turning on XMP for the RAM would probably help more than removing the operating system.

## What we tried

| Approach | Runs on | Result |
|---|---|---|
| Bare-metal kernel, booted directly in QEMU/KVM | WSL2 | Works. Boots in ~0.2 s, 44 tokens/s |
| Bootable ISO in QEMU, BIOS and UEFI firmware | WSL2 | Works. Same chat prompt as on real hardware |
| Bootable ISO on a USB stick | The real PC | Built, not booted yet |
| Linux engine (Phase 01) as a normal program | WSL2 | Works. 42 tokens/s at 6 threads |
| [jpr5/llm.asm](https://github.com/jpr5/llm.asm) fork: OpenAI-compatible server in Docker | Docker Desktop | **Works.** 44 tokens/s at 6 threads, reachable from other PCs |
| opencode against that server | Any PC | Only as a plain chat agent with all tools turned off |
| A small Python chat client (`asm_chat.py`, in this repo) | Any PC with Python | Works. The easiest way to chat with it |

## Building the bootable USB image

Everything builds on Linux. WSL2 works fine:

```bash
sudo apt install nasm binutils make qemu-system-x86 grub-pc-bin grub-efi-amd64-bin \
  grub-common mtools xorriso python3-venv ovmf

git clone https://github.com/alesha-pro/llm.asm.git && cd llm.asm
python3 -m venv ~/.venvs/llmasm && ~/.venvs/llmasm/bin/pip install numpy huggingface_hub

# Download Qwen3-0.6B (~1.5 GB) and convert it to the project's format (614 MB, takes ~5 seconds)
~/.venvs/llmasm/bin/hf download Qwen/Qwen3-0.6B config.json model.safetensors tokenizer.json \
  --local-dir models/qwen3-0.6b-bf16
~/.venvs/llmasm/bin/python scripts/export_weights.py --model-dir models/qwen3-0.6b-bf16 \
  --out models/qwen3-0.6b-q8_0.asmbin --scale-dtype fp16

make os                                              # the 32 KB kernel
make os-run MODEL=models/qwen3-0.6b-q8_0.asmbin SMP=8   # try it in a VM first
make os-iso MODEL=models/qwen3-0.6b-q8_0.asmbin         # build/asm-llm-os.iso, ~625 MB
```

The ISO holds GRUB, the kernel and the model, and boots on both BIOS and UEFI machines. Write it to a USB stick (1 GB or more) with Rufus, choosing **DD image mode** when it asks. ISO mode can break this kind of image.

Test in a VM first. If the real PC shows a black screen, you want to know the image itself is good.

### Firmware settings for a modern NVIDIA card

The 5900X has no built-in graphics, so the RTX 5080 is the only way to see anything. That causes a couple of issues:

| Setting | Why |
|---|---|
| **Resizable BAR: off** and **Above 4G Decoding: off** | With UEFI, the kernel draws its text console on the firmware's framebuffer, but only if it sits below 4 GB in the address space. With these on, a 16 GB card likely puts it higher, and you get a black screen. Turn them back on afterward |
| **Secure Boot: off** | The image's GRUB isn't signed |
| **USB legacy support: on** | The kernel only reads PS/2-style keyboard input, so it relies on the firmware making the USB keyboard look like one |
| **Boot in UEFI mode, not CSM/legacy** | Newer NVIDIA cards may not support legacy boot at all |

The other option is a PC whose CPU has built-in graphics. Intel's built-in graphics handles legacy boot reliably, which gives you a plain 80x25 text screen and avoids the framebuffer problem.

## Can I use it from another PC?

Not with the bootable version. It has no network stack at all.

There is a fork, [jpr5/llm.asm](https://github.com/jpr5/llm.asm), that wraps the same assembly engine in a small Go server with an OpenAI-compatible API (`/v1/chat/completions`, with streaming, a bearer token and TLS). It runs on Linux or in a container. The fork is also building a bootable image with its own network drivers and HTTP server, but today that only runs on ARM64, with the network cards used by AWS, Azure and Google Cloud. The x86-64 version is still in progress.

So I built the fork's server image from source and ran it in Docker Desktop:

```bash
git clone https://github.com/jpr5/llm.asm.git tie && cd tie
docker build --platform linux/amd64 --target server \
  --build-context hf-weights=<path-to>/qwen3-0.6b-bf16 -t asm-llm:server-qwen3-0.6b .

docker run -d --name asm-llm --restart unless-stopped -p 8081:8080 \
  --read-only --cap-drop ALL --security-opt no-new-privileges \
  -v <folder-with-api-key>:/secrets:ro -e API_KEY_FILE=/secrets/api-key \
  -e THREADS=6 -e CTX_LEN=4096 -e QUEUE_SIZE=16 asm-llm:server-qwen3-0.6b
```

The build takes about 100 seconds. Docker Desktop publishes the port on Windows' network interfaces, and its existing firewall rule already let other PCs on the home network reach it.

Things to know about the server:

- It handles **one request at a time** and queues the rest.
- Each request starts fresh, with no cache shared between requests, so a client has to send the whole conversation every time.
- Requests with `tools`, `stop` or `n` above 1 are rejected with an error.
- The context can go up to 4096 tokens, which is the maximum the model is converted with.

## What about opencode?

I tried it. It doesn't work as a coding agent, for two reasons:

1. **Tools.** opencode's coding agent sends tool definitions with every request, and this server rejects them. Marking the model with `"tool_call": false` doesn't stop opencode from sending them. Only `"tools": { "*": false }` does.
2. **Context.** The coding agent's built-in system prompt is longer than 4096 tokens, so it doesn't fit even with tools turned off.

What does work is a custom agent with a one-line system prompt and no tools. That gives you plain chat, nothing more. Here's the config (tested with opencode 1.18.25, which still uses the older `provider` format):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "asmllm": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "llm.asm",
      "options": {
        "baseURL": "http://<server-ip>:8081/v1",
        "apiKey": "{env:ASM_LLM_API_KEY}"
      },
      "models": {
        "qwen3-0.6b": {
          "name": "Qwen3 0.6B (llm.asm)",
          "tool_call": false,
          "limit": { "context": 4096, "output": 512 }
        }
      }
    }
  },
  "agent": {
    "asm-chat": {
      "description": "Plain chat with the llm.asm endpoint (no tools)",
      "mode": "primary",
      "model": "asmllm/qwen3-0.6b",
      "prompt": "You are a helpful, concise assistant.",
      "tools": { "*": false }
    }
  }
}
```

A 0.6B model couldn't drive a coding agent anyway. For coding, use a server that supports tool calls (like llama-server with `--jinja`) and a much bigger model.

## A simple chat client

Since opencode was overkill, I had Claude write a small terminal client instead: [`asm_chat.py`](asm_chat.py). It's one file that only uses Python's standard library, so you can copy it to any PC.

```bash
export ASM_LLM_URL=http://<server-ip>:8081/v1
export ASM_LLM_API_KEY=<your key>
python asm_chat.py                  # chat
python asm_chat.py -p "question"    # ask once and exit
python asm_chat.py --think          # show Qwen3's reasoning
```

- Answers appear word by word as they're generated, followed by token counts and speed.
- It keeps the conversation history and drops the oldest turns when the context fills up.
- Commands: `/clear`, `/think`, `/nothink`, `/system`, `/temp`, `/tokens` and `/quit`.

## Performance

Every run used the same prompt ("Explain how a CPU cache works in 3 concise sentences."), with greedy decoding. All of them produced the same 25 prompt tokens and the same 53 generated tokens, so it's a fair comparison.

| Setup | Threads / cores | Reading the prompt | Generating text | Total |
|---|---|---|---|---|
| Bare-metal kernel in QEMU/KVM | 12 | 61 tokens/s | **44 tokens/s** | ~1.6 s |
| Bare-metal kernel in QEMU/KVM | 6 | 55 tokens/s | 35–40 tokens/s | ~1.8 s |
| Bare-metal kernel in QEMU/KVM | 23 | 7–16 tokens/s | 12–30 tokens/s | 3–8 s |
| Linux engine in WSL2 | 6 | 53 tokens/s | 42 tokens/s | ~1.7 s |
| Linux engine in WSL2 | 12 | 46 tokens/s | 37 tokens/s | ~1.9 s |
| Linux engine in WSL2 | 23 | 35 tokens/s | 30 tokens/s | ~2.4 s |
| **Docker server, over HTTP** | 12 | — | 36 tokens/s | 1.9 s |
| **Docker server, over HTTP** | **6** | — | **44 tokens/s** | **1.6 s** |

### Why bare metal barely matters here

Each new token means reading all 614 MB of the model from RAM. My RAM is dual-channel DDR4-2666, which tops out at about 43 GB/s, so **no setup can go faster than about 69 tokens/s** on this PC. At 44 tokens/s we're getting about 27 GB/s, which is typical of what's achievable in practice.

That's also why more threads made things worse. Past about 6 threads they're all waiting on memory, and in a VM, extra virtual CPUs add overhead on top.

Booting from USB would remove the Hyper-V layer under WSL2 and Docker, plus whatever Windows does in the background, and the kernel uses 2 MB memory pages, which the project credits with about 10% on its test server. My estimate is about 48–55 tokens/s on real hardware, still under that ceiling. I haven't measured it yet.

The project's own benchmarks show 120+ tokens/s because they ran on an AMD EPYC server with 8 memory channels. It's the same lesson as the NPU episode: **text generation speed is mostly memory bandwidth.**

### The cheap win: XMP

The RAM is G.Skill F4-3200C16, rated for DDR4-3200 through its XMP profile, but it's running at the default 2666 because XMP is off. Turning XMP on would give about 20% more bandwidth for everything, bare metal or not.

One caution: with four dual-rank sticks (two per channel), AMD's official speed for Ryzen 5000 is 2666. Running 3200 is above spec. It often works, but run a memory test (MemTest86 or TestMem5) before trusting it, and fall back to 3000 or 2933 if it isn't stable.

The first fix was also free: dropping the server from 12 threads to 6 took it from 36 to 44 tokens/s.

## Gotchas along the way

- **WSL drive mounts.** My WSL is set up to mount Windows drives at `/c`, `/s` and so on, not `/mnt/c`. There's an empty leftover `/mnt/s` folder that fooled Claude into thinking the drive wasn't mounted.
- **KVM access.** QEMU needs access to `/dev/kvm`. My WSL user wasn't in the `kvm` group, so the VM tests ran as root.
- **Docker from WSL.** Docker Desktop's WSL integration was off for my Ubuntu distro, so `docker` inside WSL couldn't reach the engine. Running the build with the Windows `docker.exe`, pointed at `\\wsl.localhost\...` paths, worked fine.
- **Port conflicts.** Port 8080 was already taken by a llama-server I had running, so the asm-llm server went on 8081.
- **opencode config loading.** A project `opencode.json` in a folder that wasn't a git repo was listed by `opencode models` but ignored by `opencode run`. Setting `OPENCODE_CONFIG` to the file fixed that.

## Where that leaves us

- **As a demo, llm.asm is amazing.** A 32 KB kernel boots in a fifth of a second and runs a real transformer model, with output that matches the PyTorch reference token for token.
- **As something to actually use, it's limited.** The model is 0.6B parameters, it can't call tools, it only gets 4096 tokens of context, and the bootable version has no networking.
- **For serving it over the network,** the jpr5 fork's Docker image is the practical option. On this PC it's as fast as bare metal once the thread count is tuned.
- **Bare metal doesn't help much on a desktop**, because memory bandwidth is the limit, not the OS. Faster RAM (or more memory channels) is where the speed comes from.
- **Next step:** turn on XMP, boot the USB stick on the real PC, and see how close it gets to the ~69 tokens/s ceiling.

_This post was authored with the assistance of AI._
