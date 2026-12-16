from tempmail_here import Client


async def read_first(client: Client, inbox_id: str):
    page = await client.list_messages(inbox_id)
    if not page.items:
        return None
    message = await client.get_message(inbox_id, page.items[0].id)
    return await client.download_raw(inbox_id, message.id)
