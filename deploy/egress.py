"""Task-local HTTPS relay. No host resolution, certificates or decryption here."""

import asyncio
import ipaddress
import json
import socket
import ssl
import sys


async def read_hello(
    reader: asyncio.StreamReader, routes: dict[str, str]
) -> tuple[str, bytes]:
    """Ask OpenSSL for SNI, keeping the original handshake for the real server."""
    destination = None

    def server_name(_client, hostname, _context):
        nonlocal destination
        destination = routes.get(hostname)
        # Do not complete the handshake or send our own bytes to the client.
        return ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.sni_callback = server_name
    incoming = ssl.MemoryBIO()
    parser = tls.wrap_bio(incoming, ssl.MemoryBIO(), server_side=True)
    data = bytearray()
    while len(data) < 65536 and (chunk := await reader.read(65536 - len(data))):
        data.extend(chunk)
        incoming.write(chunk)
        try:
            parser.do_handshake()
        except ssl.SSLWantReadError:
            continue
        except ssl.SSLError:
            if destination:
                return destination, bytes(data)
            break
    raise ValueError("Expected TLS for an allowed registry")


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()
    writer.write_eof()


async def serve(subnet: str, routes: dict[str, str]):
    # The other interface has the default route. Never listen on that bridge.
    network = ipaddress.IPv4Network(subnet)
    addresses = socket.gethostbyname_ex(socket.gethostname())[2]
    (local,) = [ip for ip in addresses if ipaddress.IPv4Address(ip) in network]
    slots = asyncio.Semaphore(24)

    async def forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        upstream = None
        try:
            if slots.locked():
                return
            async with slots:
                async with asyncio.timeout(8):
                    ip, hello = await read_hello(reader, routes)
                    reply, upstream = await asyncio.open_connection(ip, 443)
                    upstream.write(hello)
                    await upstream.drain()
                async with asyncio.timeout(300):
                    await asyncio.gather(pipe(reader, upstream), pipe(reply, writer))
        except (OSError, ValueError):
            pass
        finally:
            writer.close()
            if upstream is not None:
                upstream.close()

    server = await asyncio.start_server(forward, local, 443)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve(sys.argv[1], json.loads(sys.argv[2])))
