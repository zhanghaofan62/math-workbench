"""Deny Python-initiated outbound network in the local workbench by default.

This is an accidental-disclosure guard, not a process sandbox. Untrusted
inputs or external converters require OS-level filesystem/network isolation.
"""
import os
import socket
import sys


def install_network_policy():
    if getattr(sys, '_mathbank_network_policy', False):
        return
    # This flag must be explicit before importing the workbench; not from .env.
    if os.environ.get('MATHBANK_ENABLE_EXTERNAL_INTEGRATIONS') == '1':
        return
    def offline(event, args):
        if event in {'socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.getnameinfo'}:
            raise PermissionError('离线模式不解析外部主机')
        if event in {'socket.connect', 'socket.sendto', 'socket.sendmsg'}:
            sock = args[0]
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                raise PermissionError('离线模式不发起网络连接（包括其他本机服务）')
    sys.addaudithook(offline)
    sys._mathbank_network_policy = True
