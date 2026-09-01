# -*- coding: utf-8 -*-
"""
Blueprint da página de manipulação em massa de planilhas (/planilhas).

Mesmo padrão do app principal: rotas finas, JSON in/out, processamento
numa thread com log via SSE e download por job. O DataFrame nunca é
serializado inteiro para o browser — só páginas de amostra.
"""
import io
import json
import queue
import threading
import time
import uuid

from flask import (Blueprint, Response, jsonify, render_template, request,
                   send_file)

from core.errors import ConversionError
from planilhas import history, loader, operations
from planilhas.operations.base import OperationContext
from planilhas.store import STORE, Dataset, new_id

bp = Blueprint("planilhas", __name__, url_prefix="/planilhas")

JOBS: dict = {}
_JOB_TTL = 3600
PAGE_MAX = 200          # teto de linhas por página de preview


def _gc_jobs():
    agora = time.time()
    for jid in [j for j, v in JOBS.items() if agora - v["ts"] > _JOB_TTL]:
        JOBS.pop(jid, None)


def _fail(msg: str, code: int = 400):
    return jsonify({"ok": False, "message": msg}), code


# --------------------------------------------------------------------------- #
# Página
# --------------------------------------------------------------------------- #
@bp.route("/")
def page():
    return render_template("planilhas.html",
                           operations=operations.all_specs())


@bp.route("/api/operations")
def api_operations():
    return jsonify({"ok": True, "operations": operations.all_specs()})


# --------------------------------------------------------------------------- #
# Upload e inspeção
# --------------------------------------------------------------------------- #
@bp.route("/api/upload", methods=["POST"])
def api_upload():
    arquivo = request.files.get("file")
    if not arquivo or not arquivo.filename:
        return _fail("Nenhum arquivo enviado.")
    raw = arquivo.read()
    if not raw:
        return _fail("Arquivo vazio.")
    try:
        info = loader.load(raw, arquivo.filename,
                           sheet=request.form.get("sheet", ""),
                           sep=request.form.get("sep", ""),
                           encoding=request.form.get("encoding", ""))
    except ConversionError as e:
        return _fail(str(e))
    except Exception as e:  # noqa: BLE001
        return _fail(f"Falha ao ler o arquivo: {e}")

    ds = Dataset(id=new_id(), filename=arquivo.filename, kind=info["kind"],
                 raw=raw, df=info["df"], sheets=info["sheets"],
                 sheet=info["sheet"], sep=info["sep"],
                 encoding=info["encoding"],
                 profile=loader.build_profile(info["df"]))
    STORE.put(ds)
    return jsonify({"ok": True, "dataset": ds.to_dict()})


@bp.route("/api/dataset/<dataset_id>/reload", methods=["POST"])
def api_reload(dataset_id):
    """Reprocessa o mesmo arquivo com outra aba/separador/encoding."""
    ds = STORE.get(dataset_id)
    if not ds:
        return _fail("Arquivo expirou da memória. Envie de novo.", 404)
    data = request.get_json(force=True) or {}
    try:
        info = loader.load(ds.raw, ds.filename, sheet=data.get("sheet", ""),
                           sep=data.get("sep", ""),
                           encoding=data.get("encoding", ""))
    except ConversionError as e:
        return _fail(str(e))
    except Exception as e:  # noqa: BLE001
        return _fail(f"Falha ao reler o arquivo: {e}")
    ds.df = info["df"]
    ds.sheets, ds.sheet = info["sheets"], info["sheet"]
    ds.sep, ds.encoding = info["sep"], info["encoding"]
    ds.profile = loader.build_profile(info["df"])
    return jsonify({"ok": True, "dataset": ds.to_dict()})


@bp.route("/api/dataset/<dataset_id>")
def api_dataset(dataset_id):
    ds = STORE.get(dataset_id)
    if not ds:
        return _fail("Arquivo expirou da memória. Envie de novo.", 404)
    return jsonify({"ok": True, "dataset": ds.to_dict()})


@bp.route("/api/dataset/<dataset_id>/rows")
def api_rows(dataset_id):
    """Página de linhas sob demanda — o arquivo inteiro nunca trafega."""
    ds = STORE.get(dataset_id)
    if not ds:
        return _fail("Arquivo expirou da memória. Envie de novo.", 404)
    try:
        offset = max(0, int(request.args.get("offset") or 0))
        limit = max(1, min(int(request.args.get("limit") or 50), PAGE_MAX))
    except ValueError:
        return _fail("offset/limit inválidos.")
    return jsonify({"ok": True, "offset": offset, "limit": limit,
                    "total": int(len(ds.df)),
                    "columns": ds.columns,
                    "rows": loader.rows_page(ds.df, offset, limit)})


@bp.route("/api/dataset/<dataset_id>", methods=["DELETE"])
def api_drop(dataset_id):
    return jsonify({"ok": STORE.drop(dataset_id)})


@bp.route("/api/datasets")
def api_datasets():
    return jsonify({"ok": True, "datasets": STORE.list()})


# --------------------------------------------------------------------------- #
# Execução
# --------------------------------------------------------------------------- #
def _run_job(job_id: str, op, ctx: OperationContext):
    job = JOBS[job_id]
    try:
        resultado = op.run(ctx)
        job["result"] = resultado
        if resultado.history:
            history.record(op.name, op.label, resultado.history)
        ctx.log("Concluído.")
    except ConversionError as e:
        job["error"] = str(e)
    except Exception as e:  # noqa: BLE001
        import traceback
        job["error"] = f"{e}\n{traceback.format_exc(limit=3)}"
    finally:
        job["done"] = True
        job["queue"].put(None)


@bp.route("/api/run", methods=["POST"])
def api_run():
    _gc_jobs()
    data = request.get_json(force=True) or {}
    op = operations.get(data.get("operation") or "")
    if not op:
        return _fail(f"Operação desconhecida: {data.get('operation')!r}")

    datasets = {}
    for role, dsid in (data.get("datasets") or {}).items():
        ds = STORE.get(dsid)
        if not ds:
            return _fail(f"Planilha '{role}' expirou da memória. "
                         "Envie o arquivo de novo.", 404)
        datasets[role] = ds

    q: queue.Queue = queue.Queue()
    ctx = OperationContext(datasets=datasets, params=data.get("params") or {},
                           log=q.put)
    erros = op.validate(ctx)
    if erros:
        return jsonify({"ok": False, "message": "\n".join(erros),
                        "errors": erros})

    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"queue": q, "done": False, "result": None,
                    "error": None, "ts": time.time()}
    threading.Thread(target=_run_job, args=(job_id, op, ctx),
                     daemon=True).start()
    return jsonify({"ok": True, "job_id": job_id})


@bp.route("/api/stream/<job_id>")
def api_stream(job_id):
    job = JOBS.get(job_id)
    if not job:
        return _fail("Job não encontrado.", 404)

    def gen():
        while True:
            try:
                linha = job["queue"].get(timeout=20)
            except queue.Empty:
                yield "event: ping\ndata: {}\n\n"
                continue
            if linha is None:
                res = job["result"]
                payload = {"error": job["error"],
                           "result": res.to_dict() if res else None}
                yield f"event: done\ndata: {json.dumps(payload)}\n\n"
                break
            yield f"data: {json.dumps({'line': linha})}\n\n"

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"})


@bp.route("/api/result/<job_id>/<key>")
def api_result_file(job_id, key):
    job = JOBS.get(job_id)
    if not job or not job.get("result"):
        return _fail("Resultado não disponível.", 404)
    for f in job["result"].files:
        if f.key == key:
            return send_file(io.BytesIO(f.data), as_attachment=True,
                             mimetype=f.mimetype, download_name=f.filename)
    return _fail("Arquivo não encontrado no resultado.", 404)


# --------------------------------------------------------------------------- #
# Histórico
# --------------------------------------------------------------------------- #
@bp.route("/api/history")
def api_history():
    try:
        limit = int(request.args.get("limit") or 50)
        offset = int(request.args.get("offset") or 0)
    except ValueError:
        return _fail("limit/offset inválidos.")
    return jsonify(history.list_recent(limit=limit, offset=offset))


@bp.route("/api/history", methods=["DELETE"])
def api_history_clear():
    return jsonify(history.clear())
