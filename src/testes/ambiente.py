"""Registra o ambiente de testes (setup) para a seção de Avaliação de Desempenho.

Como usar (na raiz do bike-safe-project, com os contêineres no ar):
    python testes/ambiente.py
Saída: testes/resultados/ambiente.json e um resumo no terminal.
"""
import json
import os
import platform
import subprocess

from comum import PASTA_RESULTADOS


def cmd(*args):
    try:
        r = subprocess.run(list(args), capture_output=True, text=True, timeout=30)
        return (r.stdout or r.stderr).strip()
    except Exception as e:
        return f"indisponível ({e.__class__.__name__})"


def memoria_gb():
    try:
        import ctypes  # Windows
        class M(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("c", ctypes.c_ulong), ("t", ctypes.c_ulonglong),
                        ("a", ctypes.c_ulonglong)] + [(f"x{i}", ctypes.c_ulonglong) for i in range(5)]
        m = M(); m.l = ctypes.sizeof(M)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return round(m.t / 2**30, 1)
    except Exception:
        try:
            return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
        except Exception:
            return None


def main():
    info = {
        "sistema_operacional": f"{platform.system()} {platform.release()} ({platform.version()})",
        "processador": platform.processor() or platform.machine(),
        "nucleos_logicos": os.cpu_count(),
        "memoria_gb": memoria_gb(),
        "python": platform.python_version(),
        "docker": cmd("docker", "--version"),
        "docker_compose": cmd("docker", "compose", "version", "--short"),
        "recursos_docker": cmd("docker", "info", "--format", "CPUs={{.NCPU}} Memoria={{.MemTotal}}"),
        "imagens": cmd("docker", "compose", "images", "--format", "table {{.Service}}\t{{.Repository}}:{{.Tag}}"),
        "java_na_api": cmd("docker", "compose", "exec", "-T", "api", "java", "-version"),
    }
    PASTA_RESULTADOS.mkdir(exist_ok=True)
    (PASTA_RESULTADOS / "ambiente.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    for k, v in info.items():
        print(f"{k:>20}: {v}")
    print(f"\nSalvo em {PASTA_RESULTADOS / 'ambiente.json'}")


if __name__ == "__main__":
    main()
