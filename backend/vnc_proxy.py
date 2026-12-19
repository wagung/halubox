import asyncio
import os
import sys
from fastapi import WebSocket, WebSocketDisconnect


async def proxy_vnc_websocket(websocket: WebSocket, vnc_host: str, vnc_port: int):
    """
    Native WebSocket-to-TCP bridge for noVNC (replaces external websockify).
    Forwards raw RFB binary frames between browser WebSocket and QEMU VNC port.
    """
    # noVNC requests the 'binary' subprotocol; accept it if offered.
    subprotocols = websocket.headers.get("sec-websocket-protocol", "")
    chosen_proto = "binary" if "binary" in subprotocols else None
    await websocket.accept(subprotocol=chosen_proto)

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(vnc_host, vnc_port),
            timeout=5.0,
        )
    except Exception as exc:
        await websocket.close(code=1011, reason=f"Tidak dapat terhubung ke VNC {vnc_host}:{vnc_port} ({exc})")
        return

    async def tcp_to_ws():
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                await websocket.send_bytes(data)
        except (WebSocketDisconnect, asyncio.CancelledError, ConnectionResetError):
            pass
        except Exception:
            pass

    async def ws_to_tcp():
        try:
            while True:
                msg = await websocket.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                data = msg.get("bytes")
                if data is None and msg.get("text") is not None:
                    data = msg["text"].encode("utf-8")
                if data:
                    writer.write(data)
                    await writer.drain()
        except (WebSocketDisconnect, asyncio.CancelledError, ConnectionResetError):
            pass
        except Exception:
            pass

    t1 = asyncio.create_task(tcp_to_ws())
    t2 = asyncio.create_task(ws_to_tcp())
    try:
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
        try:
            await websocket.close()
        except Exception:
            pass


async def proxy_serial_websocket(websocket: WebSocket, vm_name: str, is_demo: bool, vm_detail=None):
    """
    WebSocket Serial Console:
    - Real Linux KVM: bridges WebSocket <-> PTY running `virsh console <vm> --force`.
    - Demo Mode: provides an interactive simulated Linux guest console over WebSocket.
    """
    await websocket.accept()

    if is_demo or sys.platform == "win32":
        await _demo_serial_shell(websocket, vm_name, vm_detail)
        return

    # Linux real PTY bridge to `virsh console`
    import pty
    import fcntl
    import termios
    import struct

    master_fd, slave_fd = pty.openpty()
    proc = await asyncio.create_subprocess_exec(
        "virsh",
        "console",
        vm_name,
        "--force",
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
    )
    os.close(slave_fd)

    # Set non-blocking on master_fd
    flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
    fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
    # Default terminal size 80x24
    winsize = struct.pack("HHHH", 24, 100, 0, 0)
    try:
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, winsize)
    except Exception:
        pass

    loop = asyncio.get_running_loop()
    read_queue: asyncio.Queue = asyncio.Queue()

    def _on_pty_readable():
        try:
            chunk = os.read(master_fd, 4096)
            if chunk:
                read_queue.put_nowait(chunk)
            else:
                read_queue.put_nowait(None)
        except OSError:
            read_queue.put_nowait(None)

    loop.add_reader(master_fd, _on_pty_readable)

    async def pty_to_ws():
        try:
            while True:
                chunk = await read_queue.get()
                if chunk is None:
                    break
                await websocket.send_text(chunk.decode("utf-8", errors="replace"))
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass

    async def ws_to_pty():
        try:
            while True:
                text = await websocket.receive_text()
                os.write(master_fd, text.encode("utf-8"))
        except (WebSocketDisconnect, asyncio.CancelledError, OSError):
            pass

    t1 = asyncio.create_task(pty_to_ws())
    t2 = asyncio.create_task(ws_to_pty())
    try:
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
    finally:
        loop.remove_reader(master_fd)
        try:
            os.close(master_fd)
        except OSError:
            pass
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                proc.kill()
        try:
            await websocket.close()
        except Exception:
            pass


async def _demo_serial_shell(websocket: WebSocket, vm_name: str, vm_detail=None):
    vcpus = vm_detail.cpu.vcpus if vm_detail else 2
    mem_mb = vm_detail.memory.memory_mb if vm_detail else 2048
    ip_addr = (
        vm_detail.networks[0].ip_address
        if (vm_detail and vm_detail.networks and vm_detail.networks[0].ip_address)
        else "192.168.122.41"
    )
    os_hint = vm_detail.os_hint if vm_detail else "Ubuntu 24.04 LTS"

    banner = (
        f"\r\nConnected to domain '{vm_name}' (Demo Serial Console)\r\n"
        f"{os_hint} ttyS0\r\n"
        f"Ketik 'help' untuk daftar perintah simulasi.\r\n\r\n"
        f"root@{vm_name}:~# "
    )
    await websocket.send_text(banner)

    buf = ""
    try:
        while True:
            data = await websocket.receive_text()
            for ch in data:
                if ch in ("\r", "\n"):
                    cmd = buf.strip()
                    buf = ""
                    await websocket.send_text("\r\n")
                    if cmd == "help":
                        resp = (
                            "Perintah tersedia (Demo Mode):\r\n"
                            "  uname -a   - info kernel\r\n"
                            "  lscpu      - info vCPU\r\n"
                            "  free -h    - info memori RAM\r\n"
                            "  ip a       - info antarmuka jaringan\r\n"
                            "  lsblk      - info disk & partisi\r\n"
                            "  uptime     - waktu aktif VM\r\n"
                            "  clear      - bersihkan layar\r\n"
                        )
                    elif cmd.startswith("uname"):
                        resp = f"Linux {vm_name} 6.8.0-45-generic #45-Ubuntu SMP PREEMPT_DYNAMIC x86_64 GNU/Linux\r\n"
                    elif cmd == "lscpu":
                        resp = (
                            f"Architecture:        x86_64\r\n"
                            f"CPU(s):              {vcpus}\r\n"
                            f"Model name:          QEMU Virtual CPU (KVM)\r\n"
                            f"Hypervisor vendor:   KVM\r\n"
                        )
                    elif cmd.startswith("free"):
                        used = int(mem_mb * 0.42)
                        free = mem_mb - used
                        resp = (
                            f"               total        used        free\r\n"
                            f"Mem:        {mem_mb:>6}Mi    {used:>6}Mi    {free:>6}Mi\r\n"
                            f"Swap:         2048Mi         0Mi      2048Mi\r\n"
                        )
                    elif cmd.startswith("ip"):
                        resp = (
                            f"1: lo: <LOOPBACK,UP> mtu 65536\r\n"
                            f"    inet 127.0.0.1/8 scope host lo\r\n"
                            f"2: enp1s0: <BROADCAST,MULTICAST,UP> mtu 1500\r\n"
                            f"    inet {ip_addr}/24 brd 192.168.122.255 scope global dynamic enp1s0\r\n"
                        )
                    elif cmd == "lsblk":
                        lines = ["NAME   MAJ:MIN RM  SIZE RO TYPE MOUNTPOINTS"]
                        if vm_detail and vm_detail.disks:
                            for d in vm_detail.disks:
                                sz = f"{d.size_gb}G" if d.size_gb else "0B"
                                ro = "1" if d.readonly else "0"
                                mp = "/" if d.target == "vda" else ""
                                lines.append(f"{d.target:<6} 252:0    0  {sz:<5} {ro} {d.device:<4} {mp}")
                        resp = "\r\n".join(lines) + "\r\n"
                    elif cmd == "uptime":
                        resp = " 09:20:01 up 5 days,  4:12,  1 user,  load average: 0.14, 0.19, 0.16\r\n"
                    elif cmd == "clear":
                        resp = "\x1b[2J\x1b[H"
                    elif cmd == "":
                        resp = ""
                    else:
                        resp = f"bash: {cmd}: command not found (ketik 'help')\r\n"
                    await websocket.send_text(resp + f"root@{vm_name}:~# ")
                elif ch in ("\x7f", "\b"):
                    if buf:
                        buf = buf[:-1]
                        await websocket.send_text("\b \b")
                else:
                    buf += ch
                    await websocket.send_text(ch)
    except WebSocketDisconnect:
        pass
