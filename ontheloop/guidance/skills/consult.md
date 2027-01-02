# Consult guidance for this repository

Read by the caller before it dispatches a consult. The consult neither reads nor receives it.

## Dispatch

This command prints the consult class's model and the layer it comes from:
`bin/venv-python -c "from scripts.settings import load;r=load().get('project.capability_class.classes');print(r.value['consult']['claude_code_model'],r.layer)"`.
