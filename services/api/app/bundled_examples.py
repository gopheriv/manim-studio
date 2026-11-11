from pathlib import Path


def examples_directory(module_file: Path | None = None) -> Path | None:
    """Find the examples alongside the repository or the installed API container."""
    location = (module_file or Path(__file__)).resolve()
    return next((parent / "examples" for parent in location.parents if (parent / "examples").is_dir()), None)
