import pytest
from app.services.chat_service import (
    classify_conversational_intent,
    classify_founder_intent,
    classify_org_intent,
    generate_conversation_title,
    is_greeting,
)

def test_greeting_detection():
    # True greetings
    greetings = [
        "hi", "hii", "hiii", "hello", "helloo", "hey", "heyy",
        "good morning", "good evening", "good afternoon",
        "how are you", "how are you?", "how r u", "hows it going"
    ]
    for g in greetings:
        assert is_greeting(g), f"Expected '{g}' to be classified as greeting"
        is_conv, resp = classify_conversational_intent(g)
        assert is_conv is True, f"Expected is_conv True for '{g}'"
        assert "Welcome to PiyushAI" in resp, f"Expected greeting response for '{g}'"

    # Non-greetings (academic queries that must NOT be caught as greetings)
    academic_queries = [
        "ML?", "Explain PCA", "What is Linear Regression?",
        "Probability notes", "Solve this equation", "high dimension",
        "history of AI", "hi-dimensional data"
    ]
    for q in academic_queries:
        assert not is_greeting(q), f"Expected '{q}' NOT to be classified as greeting"
        is_conv, resp = classify_conversational_intent(q)
        assert is_conv is False, f"Expected is_conv False for '{q}'"
        assert resp is None or resp == ""

def test_acknowledgement_and_farewells():
    acks = ["thank you", "thanks!", "tysm", "okay", "ok", "nice", "great", "cool", "understood", "bye", "goodbye"]
    for a in acks:
        is_conv, resp = classify_conversational_intent(a)
        assert is_conv is True, f"Expected non-None intent for '{a}'"
        assert len(resp) > 0

def test_title_generation():
    assert generate_conversation_title("Explain Linear Regression") == "Linear Regression"
    assert generate_conversation_title("What is Probability?") == "Probability Basics"
    assert generate_conversation_title("Recommend ML lectures") == "Machine Learning Lectures"
    assert generate_conversation_title("What is the fee for the GATE DA course?") == "GATE DA Course Fees"
    assert generate_conversation_title("Give me Probability notes") == "Probability & Statistics Notes"
    assert generate_conversation_title("hii") == "Learning Session"
    assert generate_conversation_title("thanks") == "Study Discussion"
    assert generate_conversation_title("Who is Piyush Wairale?") == "About Piyush Wairale"
    assert generate_conversation_title("Tell me about PiyushAI") == "About PiyushAI"

def test_founder_and_org_intent():
    # Founder queries
    founder_queries = [
        "Who is Piyush Wairale?",
        "Tell me about Piyush Wairale",
        "Who is the founder of PiyushAI?",
        "What is Piyush's educational background?",
        "What is his connection with IIT Madras?",
        "What does Piyush teach?",
    ]
    for q in founder_queries:
        is_f, ans = classify_founder_intent(q)
        assert is_f is True, f"Expected founder intent for '{q}'"
        assert "Piyush Wairale" in ans
        assert "IIT Madras" in ans
        assert "30,000+" in ans

    # Organization queries
    org_queries = [
        "What is PiyushAI?",
        "Tell me about PiyushAI",
        "What does PiyushAI do?",
    ]
    for q in org_queries:
        is_o, ans = classify_org_intent(q)
        assert is_o is True, f"Expected org intent for '{q}'"
        assert "PiyushAI Edtech Pvt. Ltd." in ans
        assert "GATE Data Science" in ans

