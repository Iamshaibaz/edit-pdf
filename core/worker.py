"""Runs one tool in a process of its own: job as JSON on stdin, JSON lines on stdout.

A crash or a stuck file then can't take the window down, and Cancel is just a kill.
"""
import json
import os
import sys


def main():
    say_to = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)   # libraries that print must not mix into the messages

    def say(**message):
        say_to.write(json.dumps(message) + "\n")

    from .document import NeedPassword
    from .job import Job, ToolError
    from .registry import BY_ID, defaults
    request = json.loads(sys.stdin.readline())
    tool = BY_ID[request["tool"]]
    job = Job(request["files"], {**defaults(tool), **request["options"]}, request.get("folder"),
              request.get("passwords"), lambda done, text="": say(done=done, text=text))
    job.made = lambda path: say(made=str(path))   # so that Cancel can remove it
    try:
        tool.run(job)
        say(results=[str(p) for p in job.results], notes=job.notes)
    except NeedPassword as ex:
        say(password=ex.path, wrong=ex.wrong, results=[str(p) for p in job.results])
    except (ToolError, ValueError) as ex:
        say(error=str(ex), results=[str(p) for p in job.results])
    except PermissionError as ex:
        say(error=f"No permission to write in {os.path.dirname(ex.filename or '') or 'that folder'}. "
                  "Choose another folder under Save to.")
    except OSError as ex:
        say(error=f"{ex.strerror or ex}: {ex.filename or ''}".rstrip(": "))
    except Exception as ex:
        import traceback
        traceback.print_exc()
        say(error=f"Something went wrong with this file. ({type(ex).__name__}: {ex})")
    finally:
        job.close()


if __name__ == "__main__":
    main()
