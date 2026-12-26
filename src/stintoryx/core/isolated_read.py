"""Bounded, owned subprocess for read/query operations only.

The private pipe contains trusted application objects, never command-line secrets
or temporary payload files. No tool actions or persistent stores run in the child.
"""
import io
from email.message import Message
import pickle
import subprocess
import threading
import time
import urllib.request
import urllib.error

from .command_cancellation import checkpoint, current_scope


def run_isolated(operation, payload, *, timeout=60.0, worker_command=None):
    checkpoint()
    deadline = time.monotonic() + max(.01, float(timeout))
    scope = current_scope()
    if scope is not None:
        deadline = min(deadline, scope[1])
    from stintoryx.core.paths import worker_command as _module_command
    command = worker_command or _module_command("stintoryx.core.isolated_read_worker")
    from stintoryx.core.paths import APP_DIR
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=str(APP_DIR),
                            stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        data = pickle.dumps((operation, payload))
        completed = threading.Event()
        result = []

        def exchange():
            try:
                result.append(proc.communicate(input=data))
            except Exception as exc:
                result.append(exc)
            finally:
                completed.set()

        # On Windows communicate writes stdin synchronously before its timed
        # wait. Keep even a child that never reads a large request cancellable.
        io_thread = threading.Thread(target=exchange, name="stintoryx-read-pipes", daemon=True)
        io_thread.start()
        while not completed.wait(.05):
            checkpoint()
            if time.monotonic() >= deadline:
                raise TimeoutError("Read operation exceeded its time budget")
        checkpoint()
        if time.monotonic() >= deadline:
            raise TimeoutError("Read operation exceeded its time budget")
        if isinstance(result[0], Exception):
            raise RuntimeError("Read worker pipe failed") from None
        output, _ = result[0]
        if proc.returncode:
            raise RuntimeError("Read worker failed")
        ok, result = pickle.loads(output)
        if not ok:
            raise RuntimeError("Read operation failed: " + result)
        return result
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1)
        if 'io_thread' in locals():
            io_thread.join(timeout=1)
            if io_thread.is_alive():
                raise RuntimeError("Read worker pipes did not close")
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def open_url(request, *, timeout):
    if current_scope() is None:
        return urllib.request.urlopen(request, timeout=timeout)
    payload = (request.full_url, request.data, dict(request.header_items()), request.get_method(), timeout)
    body, headers, status = run_isolated("http", payload, timeout=timeout)
    response = io.BytesIO(body)
    response.headers = Message()
    for key, value in headers:
        response.headers[key] = value
    response.status = status
    if status >= 400:
        raise urllib.error.HTTPError(request.full_url, status, "HTTP request failed",
                                     response.headers, response)
    return response


def sdk_generate(provider, request):
    from stintoryx.ai.contracts import AIResponse
    env_name = provider._api_key_env
    payload = (dict(provider._config), {env_name: provider._secrets.get(env_name) or ""}, request)
    try:
        return run_isolated(provider.name, payload, timeout=provider._timeout)
    except Exception as exc:
        # Preserve provider error contracts; cancellation (BaseException) escapes.
        return AIResponse(text=f"{provider.name} request failed ({type(exc).__name__}).",
                          provider=provider.name, model=request.preferred_model or provider._model,
                          finish_reason="error")
