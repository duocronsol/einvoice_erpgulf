"""Reading Covoro's JSON answers."""


def json_body(r):
	"""The answer as a dict; {} when it is not a JSON object."""
	try:
		body = r.json()
	except ValueError:
		return {}
	return body if isinstance(body, dict) else {}


def error_of(body):
	"""(code, message) of a Covoro ERROR body."""
	err = body.get("error") if isinstance(body.get("error"), dict) else {}
	return err.get("code"), err.get("message")
