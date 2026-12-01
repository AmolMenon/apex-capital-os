import json
from sqlalchemy.orm import Session
from typing import List, Dict, Any
from db.models import Decision, DecisionSubject

class SimilarityService:
    @staticmethod
    def get_similar_decisions(db: Session, decision_id: int) -> List[Dict[str, Any]]:
        """
        Retrieves similar historical decisions.
        In a production environment, this would use vector embeddings of the decision
        context and objectives to perform a semantic search.
        Until then this is a plain filter, labelled as such: completed decisions
        in the same domain pack *and the same workspace*. It previously returned
        decisions from every tenant (whose titles were injected into LLM prompts)
        with a fabricated similarity_score of 0.85 (SYSTEM_AUDIT S6).
        """
        current_decision = db.query(Decision).filter(Decision.id == decision_id).first()
        if not current_decision:
            return []
            
        if current_decision.workspace_id is None:
            return []

        similar = db.query(Decision).filter(
            Decision.workspace_id == current_decision.workspace_id,
            Decision.domain_pack_id == current_decision.domain_pack_id,
            Decision.status == "Completed",
            Decision.id != decision_id
        ).all()
        
        results = []
        for d in similar:
            subj = db.query(DecisionSubject).filter(DecisionSubject.id == d.subject_id).first()
            results.append({
                "decision_id": d.id,
                "title": d.title,
                "match_basis": "same workspace and domain pack (not a semantic similarity score)",
                "subject_name": subj.name if subj else "Unknown",
                "status": d.status
            })
            
        return results
