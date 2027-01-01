"""Isolated on-device inference. Never send a model path or prompt off this computer."""

from __future__ import annotations

import ctypes
import os
import re
import secrets
import socket
import subprocess
import time
from pathlib import Path

import httpx

from . import performance
from .device import DeviceError, plan
from .paths import digest
from .resources import CATALOG, check_gguf, external_models, verify


def _bind(proc):
    """Windows closes the job handle automatically if a worker crashes."""
    if os.name != "nt":
        return None
    lib = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p
    lib.CreateJobObjectW.restype = handle
    job = handle(lib.CreateJobObjectW(None, None))
    if not job.value:
        raise OSError("无法创建本地模型作业。")
    buf = ctypes.create_string_buffer(144 if ctypes.sizeof(handle) == 8 else 112)
    ctypes.c_uint32.from_buffer(buf, 16).value = 0x2000
    if not lib.SetInformationJobObject(job, 9, buf, len(buf)) or not lib.AssignProcessToJobObject(
        job, handle(int(proc._handle))
    ):
        lib.CloseHandle(job)
        raise OSError("无法启动独立的本地推理进程。")
    return job


class LocalServer:
    def __init__(self, key, runtime, emit, stop, settings=None):
        settings = performance.effective(settings or {})
        p = performance.current(settings)
        context = max(4096, min(int(settings.get("context_size", 4096)), 16384))

        def check_space(size):
            weights = (size + performance.MIB - 1) // performance.MIB
            performance.require_memory(weights + 512 + context // 16, settings)

        if key in CATALOG:
            check_space(CATALOG[key].size)
        self.proc = None
        self.job = None
        self.endpoint = ""
        self.auth = secrets.token_urlsafe(32)
        executable = verify(runtime, emit, stop) / "llama-server.exe"
        if key.startswith("external-"):
            info = external_models().get(key)
            if not info:
                raise ValueError("请在引擎中心重新登记 GGUF 文件。")
            model = Path(info["path"])
            if model.is_file():
                check_space(model.stat().st_size)
            if not model.is_file() or digest(model, stop) != info["sha"]:
                raise ValueError("外部模型已移动或更改，请重新登记。")
        else:
            model = verify(key, emit, stop) / "model.gguf"
        check_gguf(model)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.endpoint = f"http://127.0.0.1:{port}/v1"
        parallel = max(1, min(int(settings.get("parallel", 1)), 4))
        check_space(model.stat().st_size)
        self.capacity = context
        layers = max(0, min(int(settings.get("gpu_layers", 99)), 99))
        kv = settings.get("kv_type", "f16")
        if kv not in ("f16", "q8_0"):
            raise ValueError("不支持的 KV 缓存类型。")
        params = [
            str(executable),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "-m",
            str(model),
            "-c",
            str(context * parallel),
            "-ctk",
            kv,
            "-ctv",
            kv,
            "-ngl",
            str(layers) if runtime != "llama-cpu" else "0",
            "-np",
            str(parallel),
            "--alias",
            "studio",
            "--no-webui",
            "--no-warmup",
            "--offline",
            "--log-disable",
            "--jinja",
        ]
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper()
            in (
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "PROGRAMDATA",
                "PATH",
                "SYSTEMDRIVE",
                "NUMBER_OF_PROCESSORS",
                "PROCESSOR_ARCHITECTURE",
                "PROGRAMFILES",
                "PROGRAMFILES(X86)",
            )
        }
        if p.threads:
            threads = str(p.threads)
            params += ["-t", threads, "-tb", threads, "-b", "256", "-ub", "128", "--poll", "0"]
            env.update(performance.thread_env(p))
        if runtime == "llama-cuda":
            libs = verify("cuda-libs", emit, stop)
            if not (executable.parent / "ggml-cuda.dll").is_file():
                raise ValueError("CUDA 后端缺失，请重新安装运行程序。")
            env["PATH"] = str(libs) + os.pathsep + env.get("PATH", "")
        if stop():
            raise InterruptedError()
        extra, self.device, self.label = plan(
            executable, env, runtime, settings, model, layers, context, parallel, kv
        )
        params.extend(extra)
        if p.threads:
            self.label += f" · {performance.MODES[p.name]} · {p.threads} 线程"
        emit(0, 1, self.label)
        env["LLAMA_API_KEY"] = self.auth
        try:
            self.proc = subprocess.Popen(
                params,
                env=env,
                cwd=executable.parent,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=(0x08000000 | (0x4000 if p.threads else 0)) if os.name == "nt" else 0,
            )
            self.job = _bind(self.proc)
            start = time.monotonic()
            with httpx.Client(
                timeout=0.9, trust_env=False, headers={"Authorization": "Bearer " + self.auth}
            ) as test:
                while time.monotonic() - start < (360 if p.threads else 150):
                    if stop():
                        raise InterruptedError()
                    if self.proc.poll() is not None:
                        raise DeviceError("本地运行程序退出。请检查模型架构、显存或改选 CPU。")
                    try:
                        reply = test.get(self.endpoint + "/models")
                        if reply.status_code == 200 and any(
                            v.get("id") == "studio" for v in reply.json().get("data", [])
                        ):
                            return
                    except (httpx.HTTPError, ValueError):
                        pass
                    emit(0, 1, "加载本地模型 · " + self.label)
                    time.sleep(0.22)
            raise ValueError("加载模型超时，请检查可用内存与运行程序。")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
            try:
                self.proc.wait(4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(2)
            self.proc = None
        if self.job:
            ctypes.windll.kernel32.CloseHandle(self.job)
            self.job = None


def _unknown_source(pieces, weights, terms):
    """Expand a pointer into a SentencePiece fragment to its original token."""
    if not weights or len(pieces) != len(weights):
        return "□"
    j = max(range(len(weights)), key=weights.__getitem__)
    fragment = pieces[j].lstrip("▁")
    if weights[j] < 0.22 or not fragment:
        return "□"
    if fragment in ("Å", "·", "µ", "μ", "×", "°", "±", "−", "⊥", "⁺", "⁻", "∥"):
        return fragment
    left = j
    while left and not pieces[left].startswith("▁") and pieces[left - 1].isalpha():
        left -= 1
    if (
        left
        and not pieces[left].startswith("▁")
        and pieces[left - 1].startswith("▁")
        and pieces[left - 1][1:].isalpha()
    ):
        left -= 1
    right = j + 1
    while right < len(pieces) and pieces[right].isalpha():
        right += 1
    word = "".join(pieces[left:right]).lstrip("▁")
    if not re.fullmatch(r"[A-Za-zÀ-ž]{2,60}", word):
        return "□"
    translations = {v for k, v in terms if k.casefold() == word.casefold() and v}
    return next(iter(translations)) if len(translations) == 1 else word


class Pair:
    """The packaged OPUS models use SentencePiece and a CTranslate2 decoder."""

    def __init__(self, key, source, target, emit, stop, settings=None):
        _, fr, to = key.split("-")
        if source not in ("auto", fr) or target != to:
            raise ValueError(f"该语言包只支持 {fr} → {to}，请选择对应的语言和引擎。")
        performance.require_memory(320, settings)
        folder = verify(key, emit, stop)
        import ctranslate2
        import sentencepiece

        self.sp = sentencepiece.SentencePieceProcessor(model_file=str(folder / "sentencepiece.model"))
        self.engine = ctranslate2.Translator(
            str(folder / "model"),
            device="cpu",
            compute_type="int8",
            inter_threads=1,
            intra_threads=performance.current(settings).threads or 4,
        )
        self.stop = stop
        self.target = target

    def run(self, text):
        return self._decode(text)

    def alternatives(self, text):
        """Expose the existing four beams to the scholarly symbol check."""
        if self.stop():
            raise InterruptedError()
        pieces = self.sp.encode(text, out_type=str)
        if len(pieces) > 290 or not pieces:
            return []
        result = self.engine.translate_batch(
            [pieces],
            beam_size=4,
            num_hypotheses=4,
            max_decoding_length=512,
            max_input_length=0,
            disable_unk=False,
            repetition_penalty=1.06,
        )[0]
        return ["".join(hyp).replace("▁", " ").strip() for hyp in result.hypotheses]

    def recover(self, text, terms):
        """Only on an incomplete result. Keep the normal decoder unchanged."""
        return self._decode(text, recover=True, terms=terms)

    def _decode(self, text, recover=False, terms=()):
        pieces = self.sp.encode(text, out_type=str)
        group = []
        while pieces:
            if self.stop():
                raise InterruptedError()
            limit = 290
            if len(pieces) > limit:
                last = next(
                    (
                        j
                        for j in range(limit - 1, 130, -1)
                        if pieces[j] in (".", "。", "；", "!", "?", ";", "，", ",")
                        or pieces[j].startswith("▁")
                    ),
                    limit,
                )
                limit = last if pieces[last].startswith("▁") else last + 1
            group.append(pieces[:limit])
            pieces = pieces[limit:]
        out = self.engine.translate_batch(
            group,
            beam_size=4,
            max_decoding_length=512,
            max_input_length=0,
            disable_unk=False,
            repetition_penalty=1.10 if recover else 1.06,
            no_repeat_ngram_size=5 if recover else 0,
            return_attention=recover,
        )
        lines = []
        for source, result in zip(group, out, strict=True):
            tokens = list(result.hypotheses[0])
            if recover:
                attn = result.attention[0] if result.attention else []
                for n, word in enumerate(tokens):
                    if word == "<unk>":
                        tokens[n] = _unknown_source(source, attn[n] if n < len(attn) else [], terms)
            lines.append("".join(tokens).replace("▁", " ").strip())
        return ("" if self.target == "zh" else " ").join(lines)
