"""Framework-independent rendering of the access-request pages."""

from html import escape


def _page(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} — Go</title>
</head>
<body>
  <main>
    <h1>{title}</h1>
{body}
  </main>
</body>
</html>
"""


def access_request_page(message: str, dev: bool) -> str:
    notice = "\n    <p>This is a development instance.</p>" if dev else ""
    return _page(
        "Access request resolved",
        f'    <p>{escape(message)}</p>\n    <p><a href="/app/">Return to Go</a></p>{notice}',
    )


def access_request_confirmation_page(accepted: bool, csrf: str) -> str:
    verb = "grant" if accepted else "deny"
    return _page(
        "Confirm access request",
        f"""    <p>Confirm that you want to {verb} this access request.</p>
    <form method="post">
      <input type="hidden" name="csrf" value="{escape(csrf)}">
      <button type="submit">{verb.capitalize()} access</button>
    </form>
    <p><a href="/app/">Cancel</a></p>""",
    )
