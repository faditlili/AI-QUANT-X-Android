"""Coordinate market and Edge exports as one published generation."""
from __future__ import annotations

from pathlib import Path

from .atomic_export import publish_export_directory
from .edge_export import _export_edge_data_generation


def export_training_data(store, output_dir, *, edge_db_path=None) -> dict:
    """Export market and optional Edge archives in one validated directory generation."""
    def build(staging: Path) -> dict:
        result = {"market_data": store._export_csv_gz_generation(staging)}
        if edge_db_path and Path(edge_db_path).is_file():
            result["edge_data"] = _export_edge_data_generation(edge_db_path, staging)
        return result

    return publish_export_directory(output_dir, build)
