from fastapi import APIRouter, HTTPException, Request

from app.container import get_container

router = APIRouter(prefix="/api/v1", tags=["catalog"])


@router.get("/courses")
def courses(request: Request):
    c = get_container(request)
    include_sample = c.settings.allow_sample_data
    recs = c.catalog.list_courses(include_sample=include_sample)
    for r in recs:
        if r.exam:
            c.taxonomy.merge_courses([r.exam])
    return {
        "exams": c.taxonomy.courses,
        "courses": [{"course_id": r.course_id, "title": r.title, "url": r.url, "exam": r.exam, "subjects": r.subjects,
                     "price": r.price, "is_sample": r.is_sample} for r in recs],
    }


@router.get("/courses/search")
def search_courses(request: Request, q: str = ""):
    c = get_container(request)
    include_sample = c.settings.allow_sample_data
    recs = c.catalog.list_courses(include_sample=include_sample)
    if q.strip():
        q_lower = q.lower()
        recs = [r for r in recs if q_lower in r.title.lower() or q_lower in (r.description or "").lower() or any(q_lower in s.lower() for s in r.subjects)]
    return {
        "courses": [{"course_id": r.course_id, "title": r.title, "url": r.url, "exam": r.exam, "subjects": r.subjects,
                     "price": r.price, "is_sample": r.is_sample} for r in recs]
    }


@router.get("/subjects")
def subjects(request: Request, course: str | None = None):
    c = get_container(request)
    tax = c.taxonomy
    if not course or course.strip().lower() in ("all", "all courses", "any", "(any course)", "none", "not selected", "other"):
        return {"course": None, "subjects": tax.subject_list()}

    canonical = tax.canonical_course(course)
    if not canonical:
        # Check if course matches a catalog course title or course_id
        rec = next((r for r in c.catalog.list_courses(include_sample=True)
                    if r.title.lower() == course.strip().lower() or r.course_id.lower() == course.strip().lower()), None)
        if rec:
            canonical = rec.title
            if rec.subjects:
                return {"course": canonical, "subjects": [{"name": s, "topics": tax.topics_for(s)} for s in rec.subjects]}

    if not canonical:
        valid_options = tax.courses + [r.title for r in c.catalog.list_courses(include_sample=True)]
        raise HTTPException(404, f"Unknown course '{course}'. Valid options: {', '.join(valid_options)}.")

    return {"course": canonical, "subjects": tax.subject_list(canonical)}
