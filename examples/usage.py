import asyncio
from tempmail_here import ApiError, Client


async def main():
    async with Client() as client:
        try:
            print((await client.usage()).usage.remaining)
        except ApiError as error:
            print(error.status, error.code, error.retry_after)
            raise


if __name__ == "__main__":
    asyncio.run(main())
