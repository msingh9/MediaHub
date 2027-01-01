# MediaHub — Standing Rules

These rules apply to every milestone in this project. See [agentChat/PHASE1.md](./agentChat/PHASE1.md) for the full phase plan.

1. Never write to, rename, move or delete anything in the user's media directory. Open media files read-only. This includes temporary files and previews: write those only under `data_dir`.
2. Everything runs on this Mac. Do not send media, descriptions or file names to any online service. Downloading packages and models is fine once the user agrees.
3. Ask before installing system software or downloading a model, and state the size.
4. One bad file must never stop a run. Record the error and continue.
5. A run can be interrupted at any point and started again without losing or repeating finished work.
6. Do not add features, dependencies or abstractions that the task does not ask for. If something turns out to be wrong or impossible, say so and propose a fix instead of quietly working around it.
7. Do not say something works until you have run it. Show the command and its output.
