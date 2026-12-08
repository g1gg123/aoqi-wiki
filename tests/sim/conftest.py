# -*- coding: utf-8 -*-
"""tests/sim 的公共夹具：内存与显存卫生（2026-12-08 D3a-fix 补）。

为什么需要这个文件
------------------
D3 的 Set-Transformer 用例会反复构建 3–5 个成员的集成、在 GPU 上跑多轮训练，并在多个
用例里各自造几十 MB 的合成张量。跑完一个用例后，Python 侧的对象虽然会被 GC 回收，
但：

1. **CUDA caching allocator 不会把显存还给系统**——它只把 block 放回自己的池子。
   连着跑二十多个用例，池子会持续变大，最终触发 WDDM 的显存分配失败（表现为
   进程闪退 / CUDA out of memory / 无明显报错直接退出）。
2. **Windows 上的 RSS 不会因为 del 立即可见地下降**，连续分配大块 numpy 数组容易
   把进程推到 2–3 GB，再有后台采集/游戏同时跑就真的可能闪退。

所以在每个用例结束后做三件事：gc.collect() → torch.cuda.empty_cache() → 重置
cuBLAS workspace（后者的显存池独立于 caching allocator，长期不重置会累积）。

另外把 torch 的 CPU 线程数收敛到一个小值：本仓库的测试常与后台采集/求解并发，
吃满 32 线程只会互相拖慢并放大内存峰值。
"""
import gc
import os

import pytest


def _torch_module():
    """尽力拿到 torch（没装就返回 None，绝不因缺依赖让整个 tests/sim 崩掉）。"""
    try:
        import torch
    except Exception:                                          # noqa: BLE001 - 缺依赖不算错误
        return None
    return torch


def _limit_threads():
    """把 torch 的 CPU 线程数收敛到 4（避免与后台采集抢核、放大内存峰值）。"""
    torch = _torch_module()
    if torch is None:
        return
    try:
        torch.set_num_threads(4)
        torch.set_num_interop_threads(1)
    except Exception:                                          # noqa: BLE001 - 已初始化时不可改
        pass


def _release_memory():
    """一次完整的内存卫生动作（GC + CUDA 缓存 + cuBLAS workspace）。"""
    gc.collect()
    torch = _torch_module()
    if torch is None:
        return
    try:
        if torch.cuda.is_available():
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
            # cuBLAS 的 workspace 显存池独立于 caching allocator，重置它才能真正降下来
            try:
                torch._C._cuda_clearCublasWorkspaces()
            except Exception:                                  # noqa: BLE001 - 旧版本没有
                pass
    except Exception:                                          # noqa: BLE001 - CUDA 坏了也不抛
        pass
    gc.collect()


_limit_threads()


@pytest.fixture(autouse=True)
def _memory_hygiene():
    """每个用例结束后归还显存与内存（autouse：不需要任何用例显式声明）。"""
    yield
    _release_memory()


@pytest.fixture(autouse=True)
def _reset_tf32():
    """TF32 口径必须逐用例复位：某个用例开过它，不能漏给下一个用例（影响可复现性）。"""
    yield
    torch = _torch_module()
    if torch is None:
        return
    try:
        from aoqi_sim.ml import model_transformer as MT

        MT.set_tf32(False)
    except Exception:                                          # noqa: BLE001 - 模块不可用就跳过
        try:
            torch.backends.cuda.matmul.allow_tf32 = False
            torch.backends.cudnn.allow_tf32 = False
        except Exception:                                      # noqa: BLE001
            pass


@pytest.fixture(scope="session", autouse=True)
def _session_banner():
    """会话开始时打印一次显存/内存基线，闪退时便于回溯是不是一开始就紧张。"""
    torch = _torch_module()
    if torch is not None and torch.cuda.is_available():
        try:
            free, total = torch.cuda.mem_get_info()
            print("\n[内存基线] CUDA 可用显存 %.0f / %.0f MiB（%s）"
                  % (free / 1048576.0, total / 1048576.0,
                     torch.cuda.get_device_name(0)))
        except Exception:                                      # noqa: BLE001
            pass
    yield
    _release_memory()


def pytest_runtest_teardown(item, nextitem):
    """pytest 钩子兜底：即使 autouse fixture 因异常没跑到，也在 teardown 归还显存。"""
    _release_memory()
