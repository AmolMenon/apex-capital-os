"""Evidence store (report platform Phase 1).

The central, append-only record of every material statement about a deal: what was
said or calculated, by which source, where exactly, how it is classified, how far it is
verified, what supports or contradicts it, and every analyst correction.

* classify.py  - the seven evidence classes, source reliability, confidence (one place)
* store.py     - sources, versioned statements, evidence, links, audit events, reads
* project.py   - projection of validated diligence stage outputs into the store
* coverage.py  - diligence coverage matrix, deal completeness, information requests
"""
