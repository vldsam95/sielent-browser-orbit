import base64, hashlib, pathlib, shutil, tarfile, urllib.request

package = pathlib.Path("/tmp/codex.tgz")
with (
    urllib.request.urlopen(
        "https://registry.npmjs.org/@openai/codex/-/codex-0.172.0-linux-x64.tgz",
        timeout=90,
    ) as res,
    package.open("wb") as f,
):
    shutil.copyfileobj(res, f)
with package.open("rb") as f:
    assert (
        base64.b64encode(hashlib.file_digest(f, "sha512").digest()).decode()
        == "YJq6Wz3PFXV5LZ0OQc3/o+gpM3pLmQ/8n8uM2zF/m0O/8zED+uSPT8Ln1KGRrqR8Q6eon9YdWlhueAunVTZ+eg=="
    )
with tarfile.open(package) as tf, open("codex", "wb") as out:
    shutil.copyfileobj(
        tf.extractfile("package/vendor/x86_64-unknown-linux-musl/bin/codex"), out
    )
pathlib.Path("codex").chmod(0o755)
