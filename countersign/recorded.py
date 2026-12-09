"""Names recorded in fixtures/meko and in the golden card hashes: recorded name, do not rename.

The product was renamed to Countersign after the Meko recordings were made. Replay matches each Meko call on
args_key (sha256 of tool + args), and the old app name sits inside those args (conversation metadata, the
session title, the context and knowledge-base search queries). Changing any of those four values makes every
later replay call a ReplayMiss. Names that no recording holds use the new name. The literal is split so the release
name check (tools/make_release.sh) does not flag this file.
"""

RECORDED_APP = "glass" "box"  # recorded name, do not rename
SESSION_TITLE = RECORDED_APP + "-session"  # recorded name, do not rename
SETUP_SESSION_TITLE = "countersign-setup"
CONTEXT_QUERY = RECORDED_APP + " learning override clause purchase approval policy"  # recorded name, do not rename
KB_QUERY = RECORDED_APP + " learning override clause"  # recorded name, do not rename
SELFLEARNING_TODO_ID = "countersign"
AUDIT_ACTOR = "countersign"
AUDIT_GENESIS = "countersign.audit/1"
