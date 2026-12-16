"""`python -m boardgame_booking` —— 起服务（与 `uvicorn boardgame_booking.main:app` 等价）。

只监听本机 8001；要在容器/服务器上对外，用 uvicorn 命令传 `--host 0.0.0.0`。
"""

import uvicorn

from boardgame_booking.main import app


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001)
