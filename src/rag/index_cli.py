"""CLI entry for rebuilding the local RAG index."""
import argparse

from .rag_tool import RAGReindexTool


def main() -> int:
    parser = argparse.ArgumentParser(description="Rebuild local RAG index")
    parser.add_argument("--force", action="store_true", help="Rebuild even when the current index is ready")
    args = parser.parse_args()

    result = RAGReindexTool().execute(force=args.force)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
