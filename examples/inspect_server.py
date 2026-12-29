"""Run inside the project environment. No credentials or business content printed."""
import asyncio

from better_windows_mcp.client import connect


async def main():
    async with connect() as bridge:
        print(sorted(bridge.schemas))
        result = await bridge.call("DisplayInventory")
        print(f"DisplayInventory returned {len(result)} content block(s).")


if __name__ == "__main__":
    asyncio.run(main())
