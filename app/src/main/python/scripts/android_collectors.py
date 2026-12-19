"""Android-owned, isolated entry points for optional market-data collectors."""


async def run_edge_collector(market):
    from edge.runtime import run_edge_collector as _run_edge_collector
    return await _run_edge_collector(market)


def default_edge_db_path():
    from edge.store import default_path
    return default_path()
