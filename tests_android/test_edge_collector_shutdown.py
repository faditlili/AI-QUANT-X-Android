"""Regression tests for deterministic edge collector background-task shutdown."""
import asyncio
import unittest

from scripts.edge_collect import cancel_tasks


class CollectorTaskShutdown(unittest.TestCase):
    def test_waits_for_cancelled_tasks_to_finish_cleanup(self):
        async def scenario():
            cleanup_finished = asyncio.Event()

            async def background():
                try:
                    await asyncio.Event().wait()
                finally:
                    # Yield once to prove the caller awaits asynchronous cleanup.
                    await asyncio.sleep(0)
                    cleanup_finished.set()

            task = asyncio.create_task(background())
            await asyncio.sleep(0)
            await cancel_tasks([task])
            self.assertTrue(task.done())
            self.assertTrue(cleanup_finished.is_set())

        asyncio.run(scenario())

    def test_empty_task_list_is_safe(self):
        asyncio.run(cancel_tasks([]))


if __name__ == "__main__":
    unittest.main()
