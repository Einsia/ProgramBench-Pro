<div align="center">

# ProgramBench Pro

**Can Coding Agents Rebuild Real-World GUI Applications?**

37 applications · 5 categories · 8 hours per task

![Paper: Soon](https://img.shields.io/badge/Paper-Soon-B31B1B?style=flat-square)
[![Project Page: Website](https://img.shields.io/badge/Project%20Page-Website-2D618C?style=flat-square)](https://lab.einsia.ai/programbench-pro/)
[![GitHub: Code](https://img.shields.io/badge/GitHub-Code-181717?style=flat-square&logo=github&logoColor=white)](https://github.com/Einsia/ProgramBench-Pro)
[![Hugging Face: Assets](https://img.shields.io/badge/Hugging%20Face-Assets-FFD21E?style=flat-square&logo=huggingface&logoColor=FFD21E)](https://huggingface.co/datasets/Einsia/ProgramBench-Pro)

</div>

![ProgramBench Pro: explore a reference application, build an independent implementation, and evaluate complete usage scenarios.](assets/framework.png)

## What it measures

ProgramBench Pro asks a coding agent to reconstruct a complete application from scratch. The agent receives a runtime contract and access to a running reference through the `blackbox` interface. It has **eight hours to explore, implement, and self-test** its reconstruction. The solving agent runs in an offline container, without access to the reference application's source code, binaries, feature lists, or evaluation episodes.

The tasks span five software categories across different interaction surfaces and technology stacks, including widely used applications such as Gitea, Joplin, Zotero, Audacity, and lazygit. Evaluation tests complete usage scenarios, including the visible interface, persistent state, APIs, command-line behavior, and file formats.

| Category | Tasks | Examples | What the agent must reconstruct |
| --- | ---: | --- | --- |
| Full-stack web | 7 | Gitea, Grocy, Mealie | Browser workflows, services, APIs, and persistent state |
| Browser front-end | 7 | BentoPDF, Piskel, SVG-edit | Interactive editing, document state, and import/export |
| Desktop document | 8 | Joplin, Gnumeric, Zotero | Native interfaces, documents, and application semantics |
| Desktop media | 7 | Audacity, darktable, MuseScore Studio | Media workflows, processing, and file conversion |
| Terminal TUI | 8 | lazygit, micro, VisiData | Keyboard interaction, terminal state, CLI behavior, and files |

See the [complete task catalog](docs/tasks.md) for pinned reference versions, interfaces, and episode counts.

## How it is graded

An **episode** is one complete usage scenario, starting from a clean application state. It passes only when **every scored checkpoint passes**.

| Check | How it is evaluated |
| --- | --- |
| Frontend | An agentic verifier operates the candidate and compares its functional behavior with recorded reference observations. Pixel-identical appearance is not required. |
| Backend | Deterministic scripts check APIs, CLI output, clipboard contents, files, and application state against frozen reference results. |

```text
Task score = fully passed episodes / total episodes
Benchmark score = 100 × mean(task score across all 37 tasks)
```

## Results

The paper evaluates **11 models at 21 model–effort configurations** on all 37 tasks, yielding **777 task-level evaluations**. The best overall score is **69.1**.

![ProgramBench Pro leaderboard: overall scores for the best tested configuration of each of 11 models, ranked from highest to lowest.](assets/results.png)

The figure shows each model's best **overall** configuration. See [all 21 configurations](docs/paper-results.md) and the [aggregate results in JSON](results/paper-results.json) for the paper's reported results.

## Running it

Tasks use the [Harbor](https://harborframework.com/docs) format. The paper uses **Harbor 0.24.0**; follow its documentation for installation, agent configuration, and model access.

Use **Linux x86_64**, **Python 3.12+**, Docker Engine 23+, a recent Docker Buildx, Docker Compose v2 or newer, and a kernel with **Landlock ABI 1+** enabled.

The agent has a 4-vCPU / 16-GiB quota. Reference and verifier containers need additional resources, and verification has its own time and API budget. See [resource planning](docs/running.md#resources-and-compatibility) before running several tasks concurrently.

**Build a task.** Check the [Landlock prerequisite](docs/running.md#resources-and-compatibility), then run from the repository root. This example builds micro, a terminal editor:

```bash
TASK_DIR=tasks/terminal-tui-app/micro
RUN_DIR="$(mktemp -d /tmp/programbench-pro.XXXXXXXX)"
mkdir -p "$RUN_DIR/tmp"
export TMPDIR="$RUN_DIR/tmp" PYTHONDONTWRITEBYTECODE=1
bash "$TASK_DIR/environment/build.sh"
```

This automatically fetches and SHA-256 verifies the task's frozen reference bundle and any externalized runtime assets from [Hugging Face](https://huggingface.co/datasets/Einsia/ProgramBench-Pro) (set `HF_ENDPOINT` to use a mirror, or run `python3 tools/fetch_assets.py --all` to prefetch all 37 tasks), then builds and checks the task's base, agent, reference, and verifier images. The [program-only smoke test](docs/smoke-test.md) checks one reference episode without model API calls. Keep run outputs, temporary files, and credentials outside the checkout.

**Configure the frontend verifier.** Verification uses a separate model through a host-side bridge because verifier containers are offline. Prepare `KEY_FILE` and `EVAL_BASE_URL` (and connect a private bridge directory, or let `ParallelVerifier` manage bridges automatically) as described in [benchmark setup](docs/running.md#frontend-verifier). The paper uses `kimi-k3` at `high` effort. The task images preinstall Codex CLI 0.162.1 and Claude Code 2.1.296.

**Run an evaluation with Harbor.** Because agent containers run with `network_mode = "no-network"`, pass `--allow-agent-host` for your model API host, pin `--ak version=...` to the preinstalled CLI, and disable web search:

```bash
export OPENAI_API_KEY=... # or ANTHROPIC_API_KEY=... (and optional *_BASE_URL)
PYTHONPATH="$PWD/tools" harbor run \
  --path "$TASK_DIR" \
  --agent codex --model openai/gpt-6.1-sol --effort high \
  --ak version=0.162.1 --ak disable_web_search=true \
  --allow-agent-host api.openai.com \
  --verifier harbor_parallel_verifier:ParallelVerifier \
  --verifier-kwarg "task_root=$PWD/$TASK_DIR" \
  --verifier-kwarg "image=program-bench-micro-verifier:1.0.0" \
  --verifier-kwarg "api_key_file=$KEY_FILE" \
  --verifier-kwarg "base_url=$EVAL_BASE_URL" \
  --verifier-kwarg parallelism=2 \
  --jobs-dir "$RUN_DIR/jobs"
```

See [running with Harbor](docs/running.md#run-an-evaluation-with-harbor) for Claude Code, custom `base_url` endpoints, the default verifier, and two-stage evaluation.

## Repository layout

```text
assets-manifest.json   SHA-256 index for externalized Hugging Face and OCI assets
tasks/<category>/<task>/
  task.toml            Harbor configuration and resource limits
  instruction.md       Agent-facing task and delivery contract
  environment/         Build scripts, images, and black-box runtime
  solution/            Reference installation and third-party notices
  tests/               Episode definitions and verifier (tests/data/ fetched on build)
tools/                 Asset fetcher, shared scoring, and parallel verification
```

## License

The benchmark's own code and documentation are released under [Apache-2.0](LICENSE). Reference applications, dependencies, and other third-party material retain their own licenses. Each task records these in `solution/LICENSE`, `solution/NOTICE`, `solution/LICENSES/` where present, and `solution/SOURCE.json`. Externalized frozen reference bundles, offline runtime archives, and corresponding Copyleft source archives are hosted on [Hugging Face](https://huggingface.co/datasets/Einsia/ProgramBench-Pro) with full component attributions in `LICENSING.md`.

## Citation

Coming soon.
