"""Command line interface for llama-ccp."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from .config import ConfigError, ensure_character_cards, load_project, load_settings
from .engine import EngineError, NovelEngine, RUNTIME_FILES, reset_project
from .llm import LLMError, probe_server
from .server import ManagedServer, ensure_embedding_server, ensure_server

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATE = ROOT_DIR / "templates" / "blank"


def _setup_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _progress(message: str) -> None:
    print(f"  · {message}", flush=True)


def _api_key(settings: dict[str, Any]) -> str:
    cfg = settings["llm"]
    return str(cfg.get("api_key") or os.environ.get(str(cfg.get("api_key_env") or ""), "") or "")


def _embedding_api_key(settings: dict[str, Any]) -> str:
    cfg = settings["embedding"]
    return str(cfg.get("api_key") or os.environ.get(str(cfg.get("api_key_env") or ""), "") or "")


def _parse_dice_spec(spec: str | None) -> dict[str, int]:
    """Parse 'outcome=6,branch=2' (also accepts Chinese aliases and spaces)."""
    if not spec or not spec.strip():
        return {}
    aliases = {
        "category": "event_category",
        "event_category": "event_category",
        "类别": "event_category",
        "事件类别": "event_category",
        "card": "event_card",
        "event_card": "event_card",
        "卡": "event_card",
        "事件卡": "event_card",
        "outcome": "outcome",
        "结局": "outcome",
        "结局骰": "outcome",
        "branch": "branch",
        "分支": "branch",
        "剧情分支": "branch",
    }
    result: dict[str, int] = {}
    for token in re.split(r"[,，\s]+", spec.strip()):
        if not token:
            continue
        if "=" not in token and ":" not in token:
            raise ConfigError("手动骰子格式应为 key=value，例如 outcome=6,branch=2")
        raw_key, raw_value = re.split(r"[=:]", token, maxsplit=1)
        key = aliases.get(raw_key.strip().lower()) or aliases.get(raw_key.strip())
        if key is None:
            raise ConfigError("不支持的手动骰子项：" + raw_key + "；可用：category/card/outcome/branch")
        value = raw_value.strip()
        if value.lower() in ("auto", "自动", ""):
            result.pop(key, None)
            continue
        if not re.fullmatch(r"[+-]?\d+", value):
            raise ConfigError(f"手动骰子 {raw_key} 的点数必须是整数")
        result[key] = int(value)
    return result


def _resolve_source(value: str | None) -> Path:
    if not value:
        return DEFAULT_TEMPLATE
    source = Path(value).expanduser()
    if not source.is_absolute():
        cwd_candidate = (Path.cwd() / source).resolve()
        root_candidate = (ROOT_DIR / source).resolve()
        example_candidate = (ROOT_DIR / "examples" / source).resolve()
        if cwd_candidate.is_dir():
            source = cwd_candidate
        elif root_candidate.is_dir():
            source = root_candidate
        elif example_candidate.is_dir():
            source = example_candidate
        else:
            raise ConfigError(f"找不到模板或示例项目：{value}")
    return source.resolve()


def cmd_new(args: argparse.Namespace) -> int:
    name = args.name.strip()
    if not name or name in (".", "..") or any(token in name for token in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")) or name.startswith("."):
        raise ConfigError("项目名只能是普通名称（可以含中文、字母、数字、空格、-、_），不能包含路径分隔符或特殊字符")
    source = _resolve_source(args.source)
    # Validate before copying so the author gets a clean error.
    load_project(source)
    load_settings(source)
    base = Path(args.projects_dir).expanduser() if args.projects_dir else Path.cwd() / "projects"
    dest = base / name
    if dest.exists() and any(dest.iterdir()):
        raise ConfigError(f"目标目录已存在且非空：{dest.resolve()}。换一个名字，或先备份该目录。")
    dest.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(*RUNTIME_FILES, "archive", "__pycache__", "*.pyc")
    shutil.copytree(source, dest, dirs_exist_ok=True, ignore=ignore)
    ensure_character_cards(dest)
    dest = dest.resolve()
    print(f"已创建小说项目：{dest}")
    print(f"模板来源：{source}")
    print()
    if source == DEFAULT_TEMPLATE:
        print("下一步：用编辑器打开 world.json 和 characters/<角色名>/character.json，把我写的占位内容替换成你的世界观与人设。")
    else:
        print("下一步：可以直接试跑，也可以先打开 world.json 和 characters/<角色名>/character.json 改成自己的故事。")
    print(f'  python novel.py check --project "{dest}"')
    print(f'  python novel.py describe --project "{dest}"')
    print(f'  python novel.py run --project "{dest}"')
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        raise ConfigError(f"项目目录不存在：{project}")
    story, characters = load_project(project)
    settings = load_settings(project)
    llm = settings["llm"]
    gen = settings["generation"]
    deck_count = sum(len(category["events"]) for category in story.deck)
    print(f"[配置] 《{story.title}》校验通过：{len(characters)} 个角色，{len(story.deck)} 类事件卡共 {deck_count} 张")
    for character in characters:
        print(f"  - {character.name}（{character.role}），聚光权重 {character.spotlight:g}")
    print(f"[随机] 随机种子 {story.seed}；每章 {gen['actors_per_round']} 位角色出镜，导演提 {gen['options_count']} 个分支")
    base_url = args.base_url or llm["base_url"]
    print(f"[模型] 服务地址 {base_url}；接口模式 {llm['mode']}；模型名 {llm['model']}")
    engine_path = Path(llm["engine_path"])
    model_path = Path(llm["model_path"])
    engine_ok = engine_path.is_file()
    model_ok = model_path.is_file()
    print(f"  本机引擎：{engine_path} {'[存在]' if engine_ok else '[未找到]'}")
    if model_ok:
        print(f"  本机模型：{model_path} [{model_path.stat().st_size / 1024 / 1024:.1f} MB]")
    else:
        print(f"  本机模型：{model_path} [未找到]")
    print(f"  自动启动：{'开启' if llm['auto_start'] else '关闭'}")
    ready, detail = probe_server(base_url, _api_key(settings), timeout=3.0)
    if ready:
        print(f"[服务] {detail} ✓")
    else:
        print(f"[服务] 当前未就绪：{detail}")
        if llm["auto_start"] and engine_ok and model_ok and not args.base_url:
            print("       运行 run 或 describe 时会自动启动本机 llama-server（CPU 后端）。")
        else:
            print("       请先启动 llama-server，或检查 settings.json 的 base_url / auto_start / engine_path / model_path。")
    embedding = settings["embedding"]
    if embedding["enabled"]:
        emb_model = Path(embedding["model_path"])
        emb_exists = emb_model.is_file()
        print(
            f"[记忆] 向量库：{'开启' if settings['features']['memory'] else '关闭'}；向量服务 {embedding['base_url']}（{embedding['model']}，"
            + (f"模型 {emb_model.stat().st_size / 1024 / 1024:.1f} MB" if emb_exists else "模型文件未找到")
            + f"；自动启动：{'开启' if embedding['auto_start'] else '关闭'}）"
        )
        emb_ready, emb_detail = probe_server(embedding["base_url"], _embedding_api_key(settings), timeout=1.5)
        print(f"  向量服务状态：{emb_detail}" + (" ✓" if emb_ready else "（未运行，run/ui/memory 时会自动启动）"))
    else:
        print("[记忆] 向量库：关闭")
    print(
        f"[功能] 人物关系数值图：{'开启' if settings['features']['relations'] else '关闭'}（LLM 评估："
        f"{'开启' if settings['features']['relations_llm'] else '关闭，使用规则'}）；手动骰子：支持"
    )
    state_path = project / "state.json"
    if state_path.exists():
        engine = NovelEngine(project, base_url=base_url)
        print(f"[进度] 已完成 {len(engine.state['rounds'])} 章；角色描写 {len(engine.state['descriptions'])}/{len(characters)} 个")
    else:
        print("[进度] 尚未开始创作")
    return 0


def _create_engine(
    args: argparse.Namespace,
    *,
    seed: int | None = None,
    start_server: bool = True,
    need_embedding: bool = True,
    stream_handler=None,
) -> tuple[NovelEngine, list[ManagedServer], dict[str, Any]]:
    project = Path(args.project).expanduser().resolve()
    settings = load_settings(project)
    if getattr(args, "no_auto_start", False):
        settings["llm"]["auto_start"] = False
        settings["embedding"]["auto_start"] = False
    servers: list[ManagedServer] = []
    base_url = getattr(args, "base_url", None)
    try:
        if start_server:
            if need_embedding and settings["embedding"]["enabled"]:
                emb_server = ensure_embedding_server(settings, project_dir=project, progress=_progress)
                if emb_server is not None:
                    servers.append(emb_server)
            llm_server = ensure_server(settings, project_dir=project, base_url_override=base_url, progress=_progress)
            if llm_server is not None:
                servers.append(llm_server)
        engine = NovelEngine(
            project, seed=seed, progress=_progress, base_url=base_url, stream_handler=stream_handler
        )
    except Exception:
        _stop_servers(servers)
        raise
    return engine, servers, settings


def _stop_servers(servers: list[ManagedServer]) -> None:
    for server in reversed(servers):
        try:
            server.stop()
        except Exception:
            pass


def cmd_describe(args: argparse.Namespace) -> int:
    engine, servers, _ = _create_engine(args, need_embedding=False)
    try:
        generated = engine.describe_characters(force=args.force, only=args.only)
        if not generated:
            print("角色描写已是最新，无需重写（需要重写可加 --force）。")
        else:
            for name, text in generated.items():
                print(f"\n【{name}】\n{text}\n")
            print(f"已写入：{engine.project_dir / 'characters.md'}")
        return 0
    finally:
        _stop_servers(servers)


def _print_record(engine: NovelEngine, record: dict[str, Any], elapsed: float) -> None:
    action = getattr(engine, "last_step_action", None) or {}
    if action.get("kind") == "fork":
        fork = action.get("fork") or {}
        print()
        print(f"==================== 第 {record['number']} 章 · 剧情分叉 {action.get('fork_index', 1)}（续入本章，不计入下一章） ====================")
        print(f"[RNG] 剧情分叉走向：{action.get('chosen_index')}/{len(action.get('options') or [])} → {action.get('direction', '')}")
        if action.get("manual_dice"):
            print(f"[手动骰子] {action['manual_dice']}")
        print()
        print((fork.get("prose") or "").strip())
        print()
        print(
            f"[已保存] {engine.project_dir / 'novel.md'}（本次 +{action.get('chars_added', 0)} 字；"
            f"第 {record['number']} 章共 {action.get('chars_total', 0)}/{action.get('target_chars', 0)} 字；"
            f"用时 {elapsed:.1f} 秒）",
            flush=True,
        )
        if action.get("complete"):
            print(f"[提示] 第 {record['number']} 章已写满 {action.get('target_chars', 0)} 字，下一次生成将开启第 {record['number'] + 1} 章。")
        else:
            print(f"[提示] 第 {record['number']} 章尚未写满，剩余约 {action.get('remaining_chars', 0)} 字；下一次生成将继续在本章内进行剧情分叉续写。")
        return
    print()
    print(f"==================== 第 {record['number']} 章 ====================")
    print(f"[RNG] {engine.roll_summary(record)}")
    print()
    print(record["prose"].strip())
    print()
    print(f"[已保存] {engine.project_dir / 'novel.md'}（本章用时 {elapsed:.1f} 秒）", flush=True)
    if action.get("kind") == "chapter" and action.get("target_chars", 0) > 0 and not action.get("complete"):
        print(
            f"[提示] 第 {record['number']} 章 {action.get('chars_total', 0)}/{action.get('target_chars', 0)} 字，尚未写满；"
            f"下一次生成将在本章内进行剧情分叉续写，新字数继续计入第 {record['number']} 章，不会计入下一章。"
        )


class _ConsoleStreamer:
    """Print model tokens live when `--stream` is used."""

    def __init__(self) -> None:
        self.started = False

    def __call__(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "phase_start":
            self.started = True
            print(f"\n[流式 · {event.get('label', event.get('phase'))}] ", end="", flush=True)
        elif kind == "token":
            delta = event.get("delta") or ""
            if delta:
                print(delta, end="", flush=True)
        elif kind == "phase_end":
            if self.started:
                print("\n", flush=True)
                self.started = False
        elif kind == "phase_error":
            print(f"\n[流式阶段出错] {event.get('message', '')}", flush=True)
            self.started = False


def _interactive(engine: NovelEngine, initial_overrides: dict[str, int] | None = None) -> int:
    overrides = dict(initial_overrides or {})
    print()
    print(engine.status_text())
    print()
    print("直接按 Enter：推进当前章（未满目标字数时在本章内剧情分叉续写）或开启下一章；输入任意文字：作为本轮导演指示；输入 /help 查看命令。")
    if overrides:
        print("当前手动骰子：" + "，".join(f"{key}={value}" for key, value in overrides.items()))
    while True:
        try:
            raw = input("\n你 > ").strip()
        except EOFError:
            print()
            print("输入结束，退出。进度已保存。")
            return 0
        except KeyboardInterrupt:
            print()
            print("已退出，进度已保存。")
            return 0
        if raw in ("/quit", "/exit", "/q"):
            print("已退出，进度已保存。")
            return 0
        if raw == "/help":
            print(
                "\n".join(
                    [
                        "  Enter            推进一次（最新章未满目标字数时进行剧情分叉续写，否则开启下一章）",
                        "  任意文字          作为本轮导演指示（例如：让沈砚开始怀疑白鹭）",
                        "  /auto N          连续自动推进 N 次（默认 3；未满章节会先做剧情分叉续写）",
                        "  /dice            查看本轮手动骰子",
                        "  /dice outcome=6 branch=2   手动指定结局骰/分支（可用 category/card/outcome/branch；auto 恢复自动）",
                        "  /dice clear      清除全部手动骰子",
                        "  /status          查看进度",
                        "  /describe [force] 生成/重写角色描写",
                        "  /characters      查看已生成的角色描写",
                        "  /export [md|txt] 导出小说（默认 md）",
                        "  /help            显示本帮助",
                        "  /quit            保存并退出",
                    ]
                )
            )
            continue
        if raw == "/status":
            print()
            print(engine.status_text())
            continue
        if raw == "/dice" or raw.startswith("/dice "):
            parts = raw.split(None, 1)
            if len(parts) == 1:
                print("当前手动骰子：" + ("，".join(f"{key}={value}" for key, value in overrides.items()) or "全部自动"))
            elif parts[1].strip().lower() in ("clear", "reset", "清除"):
                overrides.clear()
                print("已清除手动骰子，全部恢复自动。")
            else:
                try:
                    overrides.update(_parse_dice_spec(parts[1]))
                    print("已设置手动骰子：" + "，".join(f"{key}={value}" for key, value in overrides.items()))
                except ConfigError as exc:
                    print(f"[出错] {exc}")
            continue
        if raw == "/characters":
            path = engine.project_dir / "characters.md"
            if path.exists():
                print()
                print(path.read_text(encoding="utf-8"))
            else:
                print("还没有角色描写，可先运行 /describe。")
            continue
        if raw == "/describe" or raw.startswith("/describe "):
            force = "force" in raw.split()[1:]
            try:
                generated = engine.describe_characters(force=force)
                if generated:
                    for name, text in generated.items():
                        print(f"\n【{name}】\n{text}")
                    print(f"\n已写入：{engine.project_dir / 'characters.md'}")
                else:
                    print("角色描写已是最新（用 /describe force 可重写）。")
            except (LLMError, EngineError, ConfigError) as exc:
                print(f"[出错] {exc}")
            continue
        if raw == "/export" or raw.startswith("/export "):
            parts = raw.split()
            fmt = parts[1].lower() if len(parts) > 1 else "md"
            try:
                path = engine.export_novel(fmt=fmt)
                print(f"已导出：{path}")
            except (EngineError, OSError) as exc:
                print(f"[出错] {exc}")
            continue
        if raw == "/auto" or raw.startswith("/auto "):
            parts = raw.split()
            try:
                count = int(parts[1]) if len(parts) > 1 else 3
                if count < 1 or count > 50:
                    raise ValueError
            except ValueError:
                print("用法：/auto N（N 为 1 到 50 的整数）")
                continue
            for _ in range(count):
                started = time.monotonic()
                try:
                    record = engine.advance(dice_overrides=overrides)
                except KeyboardInterrupt:
                    print("\n已中断本章生成，未保存半成品；已完成章节不受影响。")
                    break
                except (LLMError, EngineError) as exc:
                    print(f"\n[出错] {exc}")
                    break
                _print_record(engine, record, time.monotonic() - started)
            continue
        if raw.startswith("/"):
            print("未知命令，输入 /help 查看可用命令。")
            continue

        started = time.monotonic()
        try:
            record = engine.advance(user_note=raw, dice_overrides=overrides)
        except KeyboardInterrupt:
            print("\n已中断本章生成，未保存半成品；已完成章节不受影响。")
            continue
        except (LLMError, EngineError) as exc:
            print(f"\n[出错] {exc}")
            continue
        _print_record(engine, record, time.monotonic() - started)


def cmd_run(args: argparse.Namespace) -> int:
    if args.rounds is not None and args.rounds < 1:
        raise ConfigError("--rounds 必须是正整数")
    overrides = _parse_dice_spec(getattr(args, "dice", None))
    streamer = _ConsoleStreamer() if getattr(args, "stream", False) else None
    engine, servers, _ = _create_engine(args, seed=args.seed, stream_handler=streamer)
    try:
        if args.rounds is None:
            return _interactive(engine, overrides)
        for _ in range(args.rounds):
            started = time.monotonic()
            try:
                record = engine.advance(dice_overrides=overrides)
            except (LLMError, EngineError) as exc:
                print(f"\n[出错] {exc}", file=sys.stderr)
                return 1
            _print_record(engine, record, time.monotonic() - started)
        return 0
    finally:
        _stop_servers(servers)


def cmd_status(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    engine = NovelEngine(project)
    print(engine.status_text())
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    engine = NovelEngine(project)
    path = engine.export_novel(fmt=args.format, out_path=args.out)
    print(f"已导出：{path.resolve()}")
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        raise ConfigError(f"项目目录不存在：{project}")
    if not args.yes:
        print("将把运行时文件（state.json / novel.md / characters.md / trace.jsonl 等）移入项目的 archive 目录备份，不会删除。")
        try:
            answer = input("确认继续？[y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 1
        if answer not in ("y", "yes", "是"):
            print("已取消。")
            return 1
    archive = reset_project(project)
    if archive is None:
        print("没有需要归档的运行时文件。")
    else:
        print(f"已归档到：{archive}\n项目已回到未开始状态，world.json / characters.json / settings.json 保持不变。")
    return 0


def cmd_memory(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        raise ConfigError(f"项目目录不存在：{project}")
    settings = load_settings(project)
    if not settings["embedding"]["enabled"]:
        raise ConfigError("settings.json 中 embedding.enabled 为 false，长期记忆向量库未启用")
    server: ManagedServer | None = None
    if not args.no_auto_start:
        server = ensure_embedding_server(settings, project_dir=project, progress=_progress)
    try:
        engine = NovelEngine(project)
        if engine.embedding_client is None:
            raise ConfigError("向量记忆未启用")
        if args.index or not args.query:
            result = engine.memory_index()
            print(
                f"长期记忆索引：本次新增 {result['indexed_rounds']} 章；当前共 {result['chunks']} 个片段、"
                f"覆盖章节 {result['chapters']}；模型 {result['models'] or '-'}"
            )
        if args.query:
            result = engine.search_memory(args.query, character=args.character, top_k=args.top_k)
            print(f"语义检索：“{args.query}”" + (f"（只看 {args.character} 见证过的记忆）" if args.character else ""))
            if not result["results"]:
                print("没有找到记忆片段。请先运行 --index 或在 UI 里补建索引。")
            for item in result["results"]:
                print(f"\n[第 {item['chapter']} 章 · {item['kind']} · 相似度 {item['score']:.4f} · 见证者 {'、'.join(item['witnesses'])}]")
                print(item["text"])
        elif not args.index:
            print("提示：用 --query '钟楼' [--character 林雾] 进行语义检索。")
        return 0
    finally:
        if server is not None:
            server.stop()


def cmd_report(args: argparse.Namespace) -> int:
    project = Path(args.project).expanduser().resolve()
    engine = NovelEngine(project)
    report = engine.timing_report()
    if not report["rows"]:
        print("暂无耗时记录。生成或搜索记忆后会自动记录每个阶段的耗时。")
        return 0
    print("| 阶段 | 调用次数 | 总耗时(s) | 占比 | 平均(s) | 输入 tokens | 输出 tokens | 提示处理(s) | 生成(s) | 其他开销(s) | 模型 |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for row in report["rows"]:
        print(
            f"| {row['label']} | {row['calls']} | {row['wall_ms'] / 1000:.1f} | {row['share_pct']:.1f}% | "
            f"{row['avg_ms'] / 1000:.1f} | {row['prompt_tokens'] or '-'} | {row['completion_tokens'] or '-'} | "
            f"{row['prompt_ms'] / 1000:.1f} | {row['predicted_ms'] / 1000:.1f} | {row['other_ms'] / 1000:.1f} | "
            f"{', '.join(row['models']) or '-'} |"
        )
    print(f"\n模型/向量调用累计：{report['total_calls']} 次，{report['total_wall_ms'] / 1000:.1f} 秒")
    if report["round_wall"]:
        print("按章节的实际墙钟耗时：")
        for item in report["round_wall"]:
            print(
                f"  第 {item['round']} 章：{item['wall_ms'] / 1000:.1f} 秒"
                f"（模型/向量调用 {item['llm_ms'] / 1000:.1f} 秒，本地其他开销 {item['overhead_ms'] / 1000:.1f} 秒）"
            )
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    from .web import run_ui_server

    return run_ui_server(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="novel.py",
        description="llama-ccp · 本地 llama.cpp 多角色随机推进小说工坊",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "常用流程：\n"
            "  python novel.py new my_novel --from examples/mist_harbor\n"
            "  python novel.py describe --project projects/my_novel\n"
            "  python novel.py run --project projects/my_novel\n"
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="命令")

    p_new = sub.add_parser("new", help="新建小说项目（默认使用空白模板）")
    p_new.add_argument("name", help="项目名，例如 my_novel")
    p_new.add_argument("--from", dest="source", default=None, help="复制已有项目/示例作为起点，例如 examples/mist_harbor")
    p_new.add_argument("--projects-dir", default=None, help="父目录（默认 ./projects）")
    p_new.set_defaults(func=cmd_new)

    p_check = sub.add_parser("check", help="检查配置、依赖和模型服务状态")
    p_check.add_argument("--project", required=True)
    p_check.add_argument("--base-url", default=None)
    p_check.set_defaults(func=cmd_check)

    p_des = sub.add_parser("describe", help="让模型写角色肖像与神态速写")
    p_des.add_argument("--project", required=True)
    p_des.add_argument("--only", default=None, help="只写指定角色名")
    p_des.add_argument("--force", action="store_true", help="重写已有描写")
    p_des.add_argument("--base-url", default=None)
    p_des.add_argument("--no-auto-start", action="store_true", help="不自动启动本机模型")
    p_des.set_defaults(func=cmd_describe)

    p_run = sub.add_parser("run", help="开始/继续写小说")
    p_run.add_argument("--project", required=True)
    p_run.add_argument("--rounds", type=int, default=None, help="非交互连续推进 N 次后退出（最新章未满目标字数时做剧情分叉续写）")
    p_run.add_argument("--seed", type=int, default=None, help="仅限未开始项目：覆盖随机种子")
    p_run.add_argument("--base-url", default=None, help="覆盖模型服务地址（会自动跳过本机自动启动）")
    p_run.add_argument("--no-auto-start", action="store_true", help="不自动启动本机模型")
    p_run.add_argument("--stream", action="store_true", help="在终端逐 token 实时显示模型输出（导演/角色/旁白/关系评估）")
    p_run.add_argument("--dice", default=None, help="手动指定骰子，例如 --dice \"outcome=6,branch=2\"（category/card/outcome/branch）")
    p_run.set_defaults(func=cmd_run)

    p_status = sub.add_parser("status", help="查看项目进度")
    p_status.add_argument("--project", required=True)
    p_status.set_defaults(func=cmd_status)

    p_export = sub.add_parser("export", help="导出 Markdown 或纯文本小说")
    p_export.add_argument("--project", required=True)
    p_export.add_argument("--format", choices=["md", "txt"], default=None)
    p_export.add_argument("--out", default=None, help="输出文件路径（默认项目目录下的 novel.md）")
    p_export.set_defaults(func=cmd_export)

    p_reset = sub.add_parser("reset", help="把运行时文件归档备份并重新开始")
    p_reset.add_argument("--project", required=True)
    p_reset.add_argument("--yes", action="store_true", help="跳过确认")
    p_reset.set_defaults(func=cmd_reset)

    p_memory = sub.add_parser("memory", help="长期记忆向量库：补建索引或语义检索")
    p_memory.add_argument("--project", required=True)
    p_memory.add_argument("--index", action="store_true", help="为尚未索引的章节补建向量索引")
    p_memory.add_argument("--query", default=None, help="语义检索问题")
    p_memory.add_argument("--character", default=None, help="只看该角色见证过的记忆")
    p_memory.add_argument("--top-k", type=int, default=5)
    p_memory.add_argument("--no-auto-start", action="store_true")
    p_memory.set_defaults(func=cmd_memory)

    p_report = sub.add_parser("report", help="打印各阶段耗时表")
    p_report.add_argument("--project", required=True)
    p_report.set_defaults(func=cmd_report)

    p_ui = sub.add_parser("ui", help="启动 Spinning Mist 本地图形界面")
    p_ui.add_argument("--project", default=None, help="默认打开的项目（默认选 projects 下第一个）")
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8765)
    p_ui.add_argument("--base-url", default=None, help="覆盖主模型服务地址（会跳过 LLM 自动启动）")
    p_ui.add_argument("--auto-start", action="store_true", help="启动时立即加载本地 LLM 与向量模型（默认不加载，首次生成/检查或点“启动本地模型”时按需启动）")
    p_ui.add_argument("--no-auto-start", action="store_true", help="兼容旧参数：不自动启动 LLM 与向量服务（默认现在即为按需启动）")
    p_ui.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    p_ui.set_defaults(func=cmd_ui)
    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    except (LLMError, EngineError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断。已完成的章节均已保存。", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"[文件错误] {exc}", file=sys.stderr)
        return 1
