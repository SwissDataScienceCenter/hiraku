"""Local PSI/J executor discovery for Studio."""


def _executors() -> list[str]:
    from psij import JobExecutor

    available = ["local-detached"]
    for name in ("slurm", "renku", "ssh"):
        try:
            JobExecutor.get_instance(name)
        except (ImportError, ValueError, KeyError):
            continue
        available.append(name)
    return available
