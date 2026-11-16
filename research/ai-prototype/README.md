# VERITY AI Prototype

## Overview

This folder contains the experimental AI research and development prototype for VERITY, an AI-powered meeting documentation platform with hallucination detection.

The prototype focuses on the AI and research components owned by the AI/Research Lead (Steps 7–9 of the VERITY pipeline).

## Development Progress

### Step 7 – Chunking, Embeddings and Transcript Indexing
- Used Sentence-BERT (`all-MiniLM-L6-v2`) to generate transcript embeddings.
- Used ChromaDB as the vector database.
- Implemented semantic retrieval of relevant transcript segments.
- Preserved transcript segment IDs for evidence traceability.

### Step 8 – Meeting Minutes Generation
- Used Ollama to run the local Qwen 2.5 3B model.
- Generated structured meeting documentation:
  - Meeting summary
  - Discussion points
  - Decisions
  - Open questions
  - Action items
- Designed prompts to avoid inventing meeting details, owners or deadlines.

### Step 9 – Claim Verification
- Extracted individual claims from generated meeting minutes.
- Retrieved relevant transcript evidence using ChromaDB.
- Tested Ragas Faithfulness and `nli-deberta-v3-small`.
- Classified claims as:
  - Supported
  - Partially Supported
  - Unsupported
- Preserved evidence segment IDs for traceability.
- Separated verified and unverified action items in the H3 output.

## Technologies Used

| Component | Technology |
|---|---|
| Programming language | Python |
| Development environment | Jupyter Notebook |
| Embeddings | Sentence-BERT |
| Vector database | ChromaDB |
| Local LLM | Qwen 2.5 3B via Ollama |
| Faithfulness evaluation | Ragas |
| Natural Language Inference | DeBERTa NLI |

## Folder Structure

```text
ai-prototype/
├── notebooks/
│   ├── 01_Whisper_Transcription.ipynb
│   ├── 02_Speaker_Diarization.ipynb
│   ├── 03_Combined_Transcription_Diarization.ipynb
│   ├── 04_Sentence_BERT_Embeddings.ipynb
│   ├── 05_Local_LLM_Minutes_Generation.ipynb
│   └── 06_Hallucination_Detection_Verification.ipynb
├── outputs/
│   └── verity_h3_output.json
└── README.md
```

## Current Status

This is an experimental research prototype tested using sample meeting audio and transcripts.

Steps 7–9 have been demonstrated in the prototype. The modules have not yet been integrated into the main VERITY backend.

The H3 JSON output is provided for review and discussion with the backend team before integration.

## Important Notes

- ChromaDB retrieval distances are distances, not similarity percentages. Lower distances indicate closer retrieval matches.
- NLI and Ragas scores are model-generated evaluation signals and should not be treated as ground truth.
- Claim classifications in the current experiment include manual review.
- The prototype uses sample data and requires further testing with labelled meeting datasets.

## Next Steps

1. Review the H3 JSON structure with the backend team.
2. Agree on the H3 data contract and field names.
3. Integrate the AI modules with the backend.
4. Evaluate the system using a labelled meeting dataset.

