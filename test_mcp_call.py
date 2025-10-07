import asyncio
from src.multi_mcp_manager import MultiMCPManager

async def main():
    m=MultiMCPManager()
    await m.connect_all()
    print('CALL 12306.get-stations-code-in-city (city=曲阜) ...')
    r=await m.call_tool('12306','get-stations-code-in-city',{'city':'曲阜'})
    print(r)
    await m.disconnect_all()

asyncio.run(main())
