"""Reject a catalog release below the minimum number of distinct operations."""

from ..registry import qualifying_component_count

MINIMUM_QUALIFYING_COMPONENTS = 300


def main() -> int:
    count = qualifying_component_count()
    if count < MINIMUM_QUALIFYING_COMPONENTS:
        print(f"Catalog release blocked: {count} qualifying blocks; {MINIMUM_QUALIFYING_COMPONENTS} required.")
        return 1
    print(f"Catalog release count passed: {count} qualifying blocks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
