# FinLit Sahayak — AI Agent for Digital Financial Literacy

A multilingual RAG-powered AI agent built with **IBM watsonx Orchestrate** and **Streamlit** to help users understand UPI safety, avoid digital scams, and practice safe budgeting and borrowing.

## Architecture

```mermaid
flowchart LR
    U[User - Web UI / Multilingual Query] --> G1[Input Guardrail: PII, PIN, OTP Filter]
    G1 --> API[IAM Token Auth + Orchestrate REST API]
    API --> AG[IBM watsonx Orchestrate Agent]
    AG --> KB[(RAG Knowledge Base: UPI, Fraud, Budgeting)]
    KB --> AG
    AG --> G2[Output Guardrail + Educational Disclaimer]
    G2 --> U