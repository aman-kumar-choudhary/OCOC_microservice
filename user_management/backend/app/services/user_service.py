from __future__ import annotations
import csv
from datetime import datetime, timedelta, timezone
import io
import logging
from typing import Any, Dict, List, Optional, Tuple
import uuid
# pyrefly: ignore [missing-import]
import asyncpg

from app.core.keycloak_client import keycloak_client
from app.core.redis_client import redis_client
from app.schemas.user import (
    CreateUserRequest,
    Department,
    Hostel,
    Profile,
    ProfileRequest,
    Stats,
    UpdateUserRequest,
    User,
    UserListResult,
)
from app.services.audit_service import audit_service

logger = logging.getLogger(__name__)

CATALOG_DEPARTMENT_COURSES: Dict[str, List[str]] = {
    "Department of Computer Sciences": [
        "B.Sc. IT",
        "Bachelor of Computer Application (Honors)",
        "Master of Computer Application (Data Science",
    ],
    "Department of Tourism Management": [
        "BBA Tourism Management", "MBA Tourism Management", "BBA Tourism", "MBA Tourism",
        "B.B.A Tourism & Travel Management (Honors)", "M.B.A. Tourism & Travel Management", "Ph. D. Tourism Management",
    ],
    "Department of Journalism & Mass Communication": [
        "B.A. Journalism & Mass Communication", "M.A. Journalism", "B.A. Mass Comm", "M.A. Mass Comm",
        "B.A. Journalism and Mass Communication (Honors)", "M. A. Journalism and Mass Communication", "Ph. D. Journalism and Mass Communication",
    ],
    "Department of Animation and Visual Effects": [
        "BCA", "B.Des Animation and Visual Effects", "Diploma in 3D Modeling", "B.Sc. Animation", "M.Sc. Animation",
        "B.Voc. (Bachelor of Vocation) in 3D Animation and VFX (Honors)",
    ],
    "Department of Rural Management": [
        "Diploma in Rural Development", "M.B.A. Rural Management", "Bachelor of Rural Studies (Honors)", "BBA Rural Management", "MBA Rural Management",
    ],
    "Department of Environmental Science": [
        "B.Sc Environmental Science", "M.Sc Environmental Science", "B.Sc. Environmental Science", "M.Sc. Environmental Science",
    ],
    "Department of Education": [
        "B.Ed", "M.Ed Education Studies", "B.Ed.", "B.Ed. (Bachelor of Education)", "M.Ed.", "Ph. D. Education",
    ],
    "Department of English": [
        "B.A. English Honours", "M.A. English Literature", "B.A. English (Honors)", "M.A. English",
    ],
    "Department of Psychology": [
        "B.A. Psychology", "M.A. Clinical Psychology", "B.A. Psychology (Honors)", "M.A. Counselling Psychology", "M.Sc. Counselling Psychology", "Ph. D. Psychology",
    ],
    "Department of Sanskrit and Vedic Studies": [
        "B.A. Sanskrit Studies", "M.A. Vedic Philosophy", "B.A. Sanskrit (Honors)", "M.A. Sanskrit", "Ph.D. Sanskrit",
    ],
    "Department of Hindi": [
        "B.A. Hindi", "M.A. Hindi Literature", "B.A. Hindi (Honors)", "M.A. Hindi", "Ph.D. Hindi",
    ],
    "Department of History and Indian Culture": [
        "B.A. Indian Culture & Heritage", "M.A. Ancient History", "B.A. History (Honors)", "M. A. History and Indian Culture", "Ph. D. History",
    ],
    "Department of Indian Classical Music": [
        "B.A. Indian Classical Music (Vocal)", "M.A. Classical Instruments", "B.A. Music (Vocal) (Honors)", "M.A. Music (Vocal)",
        "B.A. Music Instrumental Mridang/Tabla (Honors)", "M.A. Music (Tabla, Pakhaawaj)", "Ph. D. Indian Classical Music",
    ],
    "Department of Oriental Studies, Religious Studies & Philosophy": [
        "Diploma in Comparative Religion", "M.A. Philosophy & Religious Studies", "M.A. Hindu Studies", "M.A. Philosophy",
    ],
    "Department of Yogic Sciences and Human Consciousness": [
        "B.Sc Yogic Science", "M.Sc Yogic Science & Human Consciousness", "B.Sc. Yogic Science (Honors)", "M.Sc. Yoga Therapy",
        "M.A. Human Consciousness & Yogic Science", "M.Sc. Human Consciousness & Yogic Science", "P. G. Diploma Human Consciousness, Yoga & Alternative Therapy",
        "Certificate In Yoga And Alternative Therapy", "Ph. D. Human Consciousness & Yogic Science", "Ph. D. Oriental Studies",
    ],
    "Department of Complementary and Alternative Medicine": [
        "M.A. in Indigenous and Traditional Therapies", "M.Sc. in Indigenous and Traditional Therapies",
    ],
}


class UserService:
    async def list_users(
        self,
        conn: asyncpg.Connection,
        search: Optional[str] = None,
        user_type: Optional[str] = None,
        status: Optional[str] = None,
        school: Optional[str] = None,
        department: Optional[str] = None,
        course: Optional[str] = None,
        semester: Optional[str] = None,
        hostel_id: Optional[str] = None,
        hostel_ids: Optional[List[uuid.UUID]] = None,
        hostel_status: Optional[str] = None,
        role: Optional[str] = None,
        page: int = 1,
        limit: int = 20,
    ) -> UserListResult:
        page = max(1, page)
        limit = min(max(1, limit), 2000)
        offset = (page - 1) * limit

        clauses = []
        args = []
        idx = 1

        if user_type and user_type.strip():
            clauses.append(f"u.user_type = ${idx}")
            args.append(user_type.strip().lower())
            idx += 1
        if status and status.strip():
            clauses.append(f"u.status = ${idx}")
            args.append(status.strip().lower())
            idx += 1
        if school and school.strip():
            clauses.append(f"d.school = ${idx}")
            args.append(school.strip())
            idx += 1
        if department and department.strip():
            dept_val = department.strip()
            try:
                dept_uuid = uuid.UUID(dept_val)
                clauses.append(f"(d.id = ${idx} OR d.name = ${idx + 1})")
                args.extend([dept_uuid, dept_val])
                idx += 2
            except ValueError:
                clauses.append(f"d.name = ${idx}")
                args.append(dept_val)
                idx += 1
        if course and course.strip():
            clauses.append(f"(sp.course = ${idx} OR sp.course ILIKE ${idx})")
            args.append(course.strip())
            idx += 1
        if semester and semester.strip():
            sem_clean = semester.strip()
            sem_num = "".join(c for c in sem_clean if c.isdigit())
            if sem_num:
                clauses.append(
                    f"(sp.semester = ${idx} OR sp.semester ILIKE ${idx + 1} OR sp.semester = ${idx + 2})"
                )
                args.extend([sem_clean, f"%Semester {sem_num}%", sem_num])
                idx += 3
            else:
                clauses.append(f"sp.semester = ${idx}")
                args.append(sem_clean)
                idx += 1
        if hostel_id and hostel_id.strip():
            try:
                h_uuid = uuid.UUID(hostel_id.strip())
                clauses.append(f"sp.hostel_id = ${idx}")
                args.append(h_uuid)
                idx += 1
            except Exception:
                pass
        elif hostel_ids is not None:
            clauses.append(f"sp.hostel_id = ANY(${idx}::uuid[])")
            args.append(hostel_ids)
            idx += 1
        if hostel_status and hostel_status.strip() == "hosteller":
            clauses.append("sp.hostel_id IS NOT NULL")
        elif hostel_status and hostel_status.strip() == "day_scholar":
            clauses.append("sp.hostel_id IS NULL")

        if search and search.strip():
            s_pat = f"%{search.strip()}%"
            clauses.append(
                f"(u.email ILIKE ${idx} OR u.phone ILIKE ${idx} OR "
                f"sp.full_name ILIKE ${idx} OR fp.full_name ILIKE ${idx} OR "
                f"wp.full_name ILIKE ${idx} OR vp.full_name ILIKE ${idx} OR "
                f"sp.roll_number ILIKE ${idx} OR fp.employee_id ILIKE ${idx} OR "
                f"wp.employee_id ILIKE ${idx})"
            )
            args.append(s_pat)
            idx += 1

        if role and role.strip():
            role_norm = role.strip().upper()
            if role_norm in ("SECURITY_GUARD", "GUARD"):
                clauses.append(f"EXISTS (SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id WHERE ur.user_id = u.id AND r.name IN ('SECURITY_GUARD', 'GUARD'))")
            else:
                clauses.append(f"EXISTS (SELECT 1 FROM user_roles ur JOIN roles r ON r.id = ur.role_id WHERE ur.user_id = u.id AND r.name = ${idx})")
                args.append(role.strip())
                idx += 1

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        base_from = f"""
            FROM users u
            LEFT JOIN student_profiles sp ON sp.user_id = u.id AND u.user_type = 'student'
            LEFT JOIN faculty_profiles fp ON fp.user_id = u.id AND u.user_type = 'faculty'
            LEFT JOIN warden_profiles wdp ON wdp.user_id = u.id
            LEFT JOIN worker_profiles wp ON wp.user_id = u.id AND u.user_type = 'worker'
            LEFT JOIN visitor_profiles vp ON vp.user_id = u.id AND u.user_type = 'visitor'
            LEFT JOIN departments d ON d.id = COALESCE(sp.department_id, fp.department_id, wp.department_id)
            {where_sql}
        """

        total = await conn.fetchval(f"SELECT COUNT(*) {base_from}", *args)

        query = f"""
            SELECT u.id, u.keycloak_user_id, u.user_type, u.status, u.email, u.phone, u.created_at, u.updated_at,
                COALESCE(sp.full_name, fp.full_name, wp.full_name, vp.full_name) as full_name,
                sp.roll_number,
                COALESCE(fp.employee_id, wp.employee_id) as employee_id,
                COALESCE(sp.department_id, fp.department_id, wp.department_id) as department_id,
                sp.hostel_id,
                d.name as department,
                d.school as school,
                sp.course,
                sp.semester,
                sp.batch,
                sp.room_number,
                fp.courses,
                fp.assigned_students,
                wdp.hostel_block,
                wdp.responsibilities as warden_responsibilities,
                wp.job_type,
                wp.work_area,
                wp.shift,
                wp.assigned_location_id,
                COALESCE(fp.designation, wp.designation) as designation,
                CASE WHEN sp.hostel_id IS NOT NULL THEN TRUE ELSE FALSE END as hostel_flag,
                COALESCE(sp.emergency_contact, fp.emergency_contact, wp.emergency_contact, wdp.emergency_contact) as emergency_contact,
                sp.guardian_contact,
                COALESCE(sp.photo_reference, fp.photo_reference, wp.photo_reference, vp.photo_reference) as photo_reference,
                sp.nationality, COALESCE(sp.gov_id_type, vp.gov_id_type) AS gov_id_type,
                COALESCE(sp.gov_id_number, vp.gov_id_number) AS gov_id_number,
                vp.visit_purpose, vp.host_person, vp.host_contact,
                vp.visit_start, vp.visit_duration_days,
                vp.accompanying_count, vp.accompanying_details,
                COALESCE(sp.updated_at, fp.updated_at, wdp.updated_at, wp.updated_at, vp.updated_at) as p_updated_at,
                (SELECT rc.uid FROM rfid_cards rc JOIN user_rfid_cards urc ON urc.rfid_card_id=rc.id
                 WHERE urc.user_id=u.id AND urc.is_primary=true AND urc.unassigned_at IS NULL AND rc.status='active' LIMIT 1) AS active_rfid,
                EXISTS(SELECT 1 FROM freco_people fp_reco JOIN freco_face_embeddings fe ON fe.person_id = fp_reco.id WHERE fp_reco.external_id = u.id) AS has_face_auth
            {base_from}
            ORDER BY u.created_at DESC
            LIMIT ${idx} OFFSET ${idx + 1}
        """
        rows = await conn.fetch(query, *args, limit, offset)

        users = [self._row_to_user(r) for r in rows]
        total_pages = (total + limit - 1) // limit if total > 0 else 1
        return UserListResult(users=users, total=total, page=page, limit=limit, total_pages=total_pages)

    async def get_by_id(self, conn: asyncpg.Connection, user_id: uuid.UUID) -> Optional[User]:
        cache_key = f"user:{user_id}"
        cached = await redis_client.get(cache_key)
        if cached is not None and isinstance(cached, dict):
            try:
                return User.model_validate(cached)
            except Exception as ex:
                logger.warning("Cache deserialization error for %s: %s", cache_key, ex)

        query = """
            SELECT u.id, u.keycloak_user_id, u.user_type, u.status, u.email, u.phone, u.created_at, u.updated_at,
                COALESCE(sp.full_name, fp.full_name, wp.full_name, vp.full_name) as full_name,
                sp.roll_number,
                COALESCE(fp.employee_id, wp.employee_id) as employee_id,
                COALESCE(sp.department_id, fp.department_id, wp.department_id) as department_id,
                sp.hostel_id,
                d.name as department,
                d.school as school,
                sp.course,
                sp.semester,
                sp.batch,
                sp.room_number,
                fp.courses,
                fp.assigned_students,
                wdp.hostel_block,
                wdp.responsibilities as warden_responsibilities,
                wp.job_type,
                wp.work_area,
                wp.shift,
                wp.assigned_location_id,
                COALESCE(fp.designation, wp.designation) as designation,
                CASE WHEN sp.hostel_id IS NOT NULL THEN TRUE ELSE FALSE END as hostel_flag,
                COALESCE(sp.emergency_contact, fp.emergency_contact, wp.emergency_contact, wdp.emergency_contact) as emergency_contact,
                sp.guardian_contact,
                COALESCE(sp.photo_reference, fp.photo_reference, wp.photo_reference, vp.photo_reference) as photo_reference,
                sp.nationality, COALESCE(sp.gov_id_type, vp.gov_id_type) AS gov_id_type,
                COALESCE(sp.gov_id_number, vp.gov_id_number) AS gov_id_number,
                vp.visit_purpose, vp.host_person, vp.host_contact,
                vp.visit_start, vp.visit_duration_days,
                vp.accompanying_count, vp.accompanying_details,
                COALESCE(sp.updated_at, fp.updated_at, wdp.updated_at, wp.updated_at, vp.updated_at) as p_updated_at,
                (SELECT rc.uid FROM rfid_cards rc JOIN user_rfid_cards urc ON urc.rfid_card_id=rc.id
                 WHERE urc.user_id=u.id AND urc.is_primary=true AND urc.unassigned_at IS NULL AND rc.status='active' LIMIT 1) AS active_rfid,
                EXISTS(SELECT 1 FROM freco_people fp_reco JOIN freco_face_embeddings fe ON fe.person_id = fp_reco.id WHERE fp_reco.external_id = u.id) AS has_face_auth
            FROM users u
            LEFT JOIN student_profiles sp ON sp.user_id = u.id AND u.user_type = 'student'
            LEFT JOIN faculty_profiles fp ON fp.user_id = u.id AND u.user_type = 'faculty'
            LEFT JOIN warden_profiles wdp ON wdp.user_id = u.id
            LEFT JOIN worker_profiles wp ON wp.user_id = u.id AND u.user_type = 'worker'
            LEFT JOIN visitor_profiles vp ON vp.user_id = u.id AND u.user_type = 'visitor'
            LEFT JOIN departments d ON d.id = COALESCE(sp.department_id, fp.department_id, wp.department_id)
            WHERE u.id = $1
        """
        row = await conn.fetchrow(query, user_id)
        if not row:
            return None

        # Fetch roles
        role_rows = await conn.fetch(
            "SELECT r.name FROM roles r JOIN user_roles ur ON ur.role_id = r.id WHERE ur.user_id = $1",
            user_id,
        )
        user = self._row_to_user(row)
        user.roles = [r["name"] for r in role_rows]

        # Cache in Redis with 300s TTL
        await redis_client.set(cache_key, user.model_dump(), ex=300)
        return user

    async def create_user(
        self,
        conn: asyncpg.Connection,
        actor_id: Optional[str],
        req: CreateUserRequest,
    ) -> User:
        raw_type = (req.user_type or "student").lower()
        is_faculty_warden = raw_type in ("faculty_warden", "faculty+warden")
        user_type = "faculty" if is_faculty_warden else raw_type

        # Check if user already exists (deduplication)
        existing_user = await conn.fetchrow(
            "SELECT id, user_type, email, phone, keycloak_user_id, status FROM users WHERE LOWER(email) = LOWER($1)",
            req.email,
        )

        is_existing = existing_user is not None
        user_id = existing_user["id"] if is_existing else uuid.uuid4()
        keycloak_id = existing_user["keycloak_user_id"] if is_existing else None

        # Department & hostel UUID validation
        dept_uuid = None
        if req.profile.department_id:
            try:
                dept_uuid = uuid.UUID(str(req.profile.department_id))
            except Exception:
                pass
        elif req.profile.department:
            d_row = await conn.fetchrow("SELECT id FROM departments WHERE name ILIKE $1 OR code ILIKE $1", req.profile.department)
            if d_row:
                dept_uuid = d_row["id"]

        hostel_uuid = None
        if req.profile.hostel_id:
            try:
                hostel_uuid = uuid.UUID(str(req.profile.hostel_id))
            except Exception:
                pass
        elif getattr(req.profile, "hostel", None):
            h_row = await conn.fetchrow("SELECT id FROM hostels WHERE name ILIKE $1 OR code ILIKE $1", req.profile.hostel)
            if h_row:
                hostel_uuid = h_row["id"]

        loc_uuid = None
        if req.profile.assigned_location_id:
            try:
                loc_uuid = uuid.UUID(str(req.profile.assigned_location_id))
            except Exception:
                pass

        # 1. Insert or update users table
        async with conn.transaction():
            if not is_existing:
                await conn.execute(
                    """
                    INSERT INTO users (id, user_type, status, email, phone, created_at, updated_at)
                    VALUES ($1, $2, 'active', $3, $4, now(), now())
                    """,
                    user_id,
                    user_type,
                    req.email.lower(),
                    req.phone,
                )
            else:
                await conn.execute(
                    """
                    UPDATE users
                    SET phone = COALESCE($1, phone), updated_at = now()
                    WHERE id = $2
                    """,
                    req.phone,
                    user_id,
                )

            # Role-specific profiles
            if user_type == "student":
                await conn.execute(
                    """
                    INSERT INTO student_profiles (
                        user_id, full_name, roll_number, department_id, course, semester,
                        batch, hostel_id, room_number, emergency_contact, guardian_contact, photo_reference,
                        nationality, gov_id_type, gov_id_number, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, now())
                    ON CONFLICT (user_id) DO UPDATE SET
                        full_name = EXCLUDED.full_name,
                        roll_number = COALESCE(EXCLUDED.roll_number, student_profiles.roll_number),
                        department_id = COALESCE(EXCLUDED.department_id, student_profiles.department_id),
                        course = COALESCE(EXCLUDED.course, student_profiles.course),
                        semester = COALESCE(EXCLUDED.semester, student_profiles.semester),
                        batch = COALESCE(EXCLUDED.batch, student_profiles.batch),
                        hostel_id = COALESCE(EXCLUDED.hostel_id, student_profiles.hostel_id),
                        room_number = COALESCE(EXCLUDED.room_number, student_profiles.room_number),
                        emergency_contact = COALESCE(EXCLUDED.emergency_contact, student_profiles.emergency_contact),
                        guardian_contact = COALESCE(EXCLUDED.guardian_contact, student_profiles.guardian_contact),
                        photo_reference = COALESCE(EXCLUDED.photo_reference, student_profiles.photo_reference),
                        nationality = COALESCE(EXCLUDED.nationality, student_profiles.nationality),
                        gov_id_type = COALESCE(EXCLUDED.gov_id_type, student_profiles.gov_id_type),
                        gov_id_number = COALESCE(EXCLUDED.gov_id_number, student_profiles.gov_id_number),
                        updated_at = now()
                    """,
                    user_id,
                    req.profile.full_name,
                    req.profile.roll_number,
                    dept_uuid,
                    req.profile.course,
                    req.profile.semester,
                    req.profile.batch,
                    hostel_uuid,
                    req.profile.room_number,
                    req.profile.emergency_contact,
                    req.profile.guardian_contact,
                    req.profile.photo_reference,
                    req.profile.nationality,
                    req.profile.gov_id_type,
                    req.profile.gov_id_number,
                )
                if hostel_uuid:
                    await conn.execute(
                        """
                        INSERT INTO student_hostel_status (student_id, current_status, last_event_time)
                        VALUES ($1, 'INSIDE', now())
                        ON CONFLICT (student_id) DO NOTHING
                        """,
                        user_id,
                    )

            if user_type == "faculty" or is_faculty_warden:
                await conn.execute(
                    """
                    INSERT INTO faculty_profiles (
                        user_id, full_name, employee_id, department_id, designation,
                        courses, assigned_students, emergency_contact, photo_reference, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, now())
                    ON CONFLICT (user_id) DO UPDATE SET
                        full_name = EXCLUDED.full_name,
                        employee_id = COALESCE(EXCLUDED.employee_id, faculty_profiles.employee_id),
                        department_id = COALESCE(EXCLUDED.department_id, faculty_profiles.department_id),
                        designation = COALESCE(EXCLUDED.designation, faculty_profiles.designation),
                        courses = COALESCE(EXCLUDED.courses, faculty_profiles.courses),
                        assigned_students = COALESCE(EXCLUDED.assigned_students, faculty_profiles.assigned_students),
                        emergency_contact = COALESCE(EXCLUDED.emergency_contact, faculty_profiles.emergency_contact),
                        photo_reference = COALESCE(EXCLUDED.photo_reference, faculty_profiles.photo_reference),
                        updated_at = now()
                    """,
                    user_id,
                    req.profile.full_name,
                    req.profile.employee_id,
                    dept_uuid,
                    req.profile.designation,
                    req.profile.courses,
                    req.profile.assigned_students,
                    req.profile.emergency_contact,
                    req.profile.photo_reference,
                )

            if is_faculty_warden or user_type == "warden" or req.profile.hostel_block or req.profile.warden_responsibilities:
                resp = req.profile.warden_responsibilities or "Hostel Caretaker & Disciplinary Warden"
                await conn.execute(
                    """
                    INSERT INTO warden_profiles (
                        user_id, hostel_id, hostel_block, responsibilities, emergency_contact, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, now())
                    ON CONFLICT (user_id) DO UPDATE SET
                        hostel_id = COALESCE(EXCLUDED.hostel_id, warden_profiles.hostel_id),
                        hostel_block = COALESCE(EXCLUDED.hostel_block, warden_profiles.hostel_block),
                        responsibilities = COALESCE(EXCLUDED.responsibilities, warden_profiles.responsibilities),
                        emergency_contact = COALESCE(EXCLUDED.emergency_contact, warden_profiles.emergency_contact),
                        updated_at = now()
                    """,
                    user_id, hostel_uuid, req.profile.hostel_block, resp, req.profile.emergency_contact,
                )
                if hostel_uuid:
                    await conn.execute(
                        """
                        INSERT INTO warden_hostels (id, user_id, hostel_id, hostel_block, responsibilities, created_at, updated_at)
                        VALUES (gen_random_uuid(), $1, $2, $3, $4, now(), now())
                        ON CONFLICT DO NOTHING
                        """,
                        user_id, hostel_uuid, req.profile.hostel_block, resp,
                    )

            if user_type == "worker":
                job = req.profile.job_type or req.profile.designation or "Campus Operations"
                await conn.execute(
                    """
                    INSERT INTO worker_profiles (
                        user_id, full_name, employee_id, department_id, designation,
                        job_type, work_area, shift, assigned_location_id,
                        emergency_contact, photo_reference, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, now())
                    ON CONFLICT (user_id) DO UPDATE SET
                        full_name = EXCLUDED.full_name,
                        employee_id = COALESCE(EXCLUDED.employee_id, worker_profiles.employee_id),
                        department_id = COALESCE(EXCLUDED.department_id, worker_profiles.department_id),
                        designation = COALESCE(EXCLUDED.designation, worker_profiles.designation),
                        job_type = COALESCE(EXCLUDED.job_type, worker_profiles.job_type),
                        work_area = COALESCE(EXCLUDED.work_area, worker_profiles.work_area),
                        shift = COALESCE(EXCLUDED.shift, worker_profiles.shift),
                        assigned_location_id = COALESCE(EXCLUDED.assigned_location_id, worker_profiles.assigned_location_id),
                        emergency_contact = COALESCE(EXCLUDED.emergency_contact, worker_profiles.emergency_contact),
                        photo_reference = COALESCE(EXCLUDED.photo_reference, worker_profiles.photo_reference),
                        updated_at = now()
                    """,
                    user_id,
                    req.profile.full_name,
                    req.profile.employee_id,
                    dept_uuid,
                    req.profile.designation,
                    job,
                    req.profile.work_area,
                    req.profile.shift,
                    loc_uuid,
                    req.profile.emergency_contact,
                    req.profile.photo_reference,
                )
                if loc_uuid:
                    await conn.execute(
                        """
                        INSERT INTO user_location_access (id, user_id, location_id, access_level, status, reason, created_at, updated_at)
                        VALUES (gen_random_uuid(), $1, $2, 'ENTRY', 'active', $3, now(), now())
                        ON CONFLICT (user_id, location_id, access_level) DO NOTHING
                        """,
                        user_id, loc_uuid, f"Shift: {req.profile.shift or 'Standard'} | Area: {req.profile.work_area or 'General'}",
                    )

            if user_type == "visitor":
                v_valid_until = None
                if req.profile.valid_until:
                    try:
                        v_valid_until = datetime.fromisoformat(req.profile.valid_until.replace("Z", "+00:00"))
                    except Exception:
                        pass
                if not v_valid_until and req.profile.visit_duration_days:
                    v_valid_until = datetime.now(timezone.utc) + timedelta(days=req.profile.visit_duration_days)

                allowed_uuids: List[uuid.UUID] = []
                if req.profile.allowed_location_ids:
                    for a_id in req.profile.allowed_location_ids:
                        try:
                            allowed_uuids.append(uuid.UUID(str(a_id)))
                        except Exception:
                            pass

                await conn.execute(
                    """
                    INSERT INTO visitor_profiles (
                        user_id, full_name, gov_id_type, gov_id_number, visit_purpose,
                        host_person, host_contact, visit_duration_days, photo_reference,
                        valid_until, allowed_location_ids, accompanying_count, accompanying_details, updated_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, now())
                    ON CONFLICT (user_id) DO UPDATE SET
                        full_name = EXCLUDED.full_name,
                        gov_id_type = COALESCE(EXCLUDED.gov_id_type, visitor_profiles.gov_id_type),
                        gov_id_number = COALESCE(EXCLUDED.gov_id_number, visitor_profiles.gov_id_number),
                        visit_purpose = COALESCE(EXCLUDED.visit_purpose, visitor_profiles.visit_purpose),
                        host_person = COALESCE(EXCLUDED.host_person, visitor_profiles.host_person),
                        host_contact = COALESCE(EXCLUDED.host_contact, visitor_profiles.host_contact),
                        visit_duration_days = COALESCE(EXCLUDED.visit_duration_days, visitor_profiles.visit_duration_days),
                        photo_reference = COALESCE(EXCLUDED.photo_reference, visitor_profiles.photo_reference),
                        valid_until = COALESCE(EXCLUDED.valid_until, visitor_profiles.valid_until),
                        allowed_location_ids = COALESCE(EXCLUDED.allowed_location_ids, visitor_profiles.allowed_location_ids),
                        accompanying_count = EXCLUDED.accompanying_count,
                        accompanying_details = EXCLUDED.accompanying_details,
                        updated_at = now()
                    """,
                    user_id,
                    req.profile.full_name,
                    req.profile.gov_id_type,
                    req.profile.gov_id_number,
                    req.profile.visit_purpose,
                    req.profile.host_person or req.profile.host_contact,
                    req.profile.host_contact,
                    req.profile.visit_duration_days,
                    req.profile.photo_reference,
                    v_valid_until,
                    allowed_uuids if allowed_uuids else None,
                    max(0, req.profile.accompanying_count or 0),
                    (req.profile.accompanying_details or "").strip(),
                )

                for a_uuid in allowed_uuids:
                    await conn.execute(
                        """
                        INSERT INTO user_location_access (
                            id, user_id, location_id, access_level, status, valid_until, reason, created_at, updated_at
                        ) VALUES (gen_random_uuid(), $1, $2, 'ENTRY', 'active', $3, $4, now(), now())
                        ON CONFLICT (user_id, location_id, access_level) DO UPDATE SET
                            status = EXCLUDED.status,
                            valid_until = EXCLUDED.valid_until,
                            updated_at = now()
                        """,
                        user_id, a_uuid, v_valid_until, f"Visitor Pass: {req.profile.visit_purpose or 'Campus Visit'}",
                    )

            # Assign roles in user_roles
            roles_to_assign = set()
            if req.roles:
                for r in req.roles:
                    roles_to_assign.add(str(r).strip().upper())
            elif is_faculty_warden:
                roles_to_assign.add("FACULTY")
                roles_to_assign.add("WARDEN")
            else:
                roles_to_assign.add(user_type.upper())

            if roles_to_assign:
                db_roles = await conn.fetch("SELECT id, name FROM roles WHERE name = ANY($1::text[])", list(roles_to_assign))
                for r_row in db_roles:
                    await conn.execute(
                        """
                        INSERT INTO user_roles (user_id, role_id, assigned_at)
                        VALUES ($1, $2, now())
                        ON CONFLICT (user_id, role_id) DO NOTHING
                        """,
                        user_id,
                        r_row["id"],
                    )

        # 2. Keycloak Account sync
        first_name, last_name = req.profile.full_name, "User"
        if " " in req.profile.full_name.strip():
            parts = req.profile.full_name.strip().split(" ", 1)
            first_name, last_name = parts[0], parts[1]

        if not keycloak_id and req.password:
            try:
                keycloak_id = await keycloak_client.create_user(
                    username=req.email.lower(),
                    email=req.email.lower(),
                    first_name=first_name,
                    last_name=last_name,
                    password=req.password,
                    attributes={"user_type": [user_type], "user_id": [str(user_id)]},
                )
                await conn.execute("UPDATE users SET keycloak_user_id=$1 WHERE id=$2", keycloak_id, user_id)
            except Exception as e:
                logger.warning("Keycloak user sync failed (continuing in dev/test): %s", e)
        elif keycloak_id and req.password:
            try:
                await keycloak_client.reset_password(keycloak_id, req.password, temporary=False)
                await keycloak_client.clear_required_actions(keycloak_id)
            except Exception as e:
                logger.warning("Keycloak password reset warning: %s", e)

        # 3. Synchronize Keycloak realm roles
        if keycloak_id and roles_to_assign:
            try:
                from app.services.role_service import role_service
                await role_service.sync_keycloak_roles(keycloak_id, list(roles_to_assign))
            except Exception as e:
                logger.warning("Keycloak role mapping sync warning: %s", e)

        created_user = await self.get_by_id(conn, user_id)
        if not created_user:
            raise RuntimeError("User created but could not be retrieved")

        await audit_service.log(
            conn=conn,
            actor_id=actor_id,
            operation="USER_CREATED",
            entity_type="user",
            entity_id=str(user_id),
            after_state=created_user.model_dump(),
        )

        await redis_client.invalidate_user_cache(user_id, email=req.email, keycloak_sub=keycloak_id)
        return created_user

    async def update_user(
        self,
        conn: asyncpg.Connection,
        actor_id: Optional[str],
        user_id: uuid.UUID,
        req: UpdateUserRequest,
    ) -> User:
        current_user = await self.get_by_id(conn, user_id)
        if not current_user:
            raise ValueError("User not found")

        user_type = current_user.user_type.lower()

        async with conn.transaction():
            if req.phone is not None:
                await conn.execute(
                    "UPDATE users SET phone=$1, updated_at=now() WHERE id=$2",
                    req.phone,
                    user_id,
                )

            if req.profile:
                p = req.profile
                dept_uuid = uuid.UUID(str(p.department_id)) if p.department_id else None
                hostel_uuid = uuid.UUID(str(p.hostel_id)) if p.hostel_id else None

                loc_uuid = uuid.UUID(str(p.assigned_location_id)) if p.assigned_location_id else None

                if user_type == "student":
                    await conn.execute(
                        """
                        UPDATE student_profiles SET
                            full_name = COALESCE($2, full_name),
                            roll_number = COALESCE($3, roll_number),
                            department_id = COALESCE($4, department_id),
                            course = COALESCE($5, course),
                            semester = COALESCE($6, semester),
                            batch = COALESCE($7, batch),
                            hostel_id = COALESCE($8, hostel_id),
                            room_number = COALESCE($9, room_number),
                            emergency_contact = COALESCE($10, emergency_contact),
                            guardian_contact = COALESCE($11, guardian_contact),
                            photo_reference = COALESCE($12, photo_reference),
                            nationality = COALESCE($13, nationality),
                            gov_id_type = COALESCE($14, gov_id_type),
                            gov_id_number = COALESCE($15, gov_id_number),
                            updated_at = now()
                        WHERE user_id = $1
                        """,
                        user_id,
                        p.full_name,
                        p.roll_number,
                        dept_uuid,
                        p.course,
                        p.semester,
                        p.batch,
                        hostel_uuid,
                        p.room_number,
                        p.emergency_contact,
                        p.guardian_contact,
                        p.photo_reference,
                        p.nationality,
                        p.gov_id_type,
                        p.gov_id_number,
                    )
                elif user_type == "faculty":
                    await conn.execute(
                        """
                        UPDATE faculty_profiles SET
                            full_name = COALESCE($2, full_name),
                            employee_id = COALESCE($3, employee_id),
                            department_id = COALESCE($4, department_id),
                            designation = COALESCE($5, designation),
                            courses = COALESCE($6, courses),
                            assigned_students = COALESCE($7, assigned_students),
                            emergency_contact = COALESCE($8, emergency_contact),
                            photo_reference = COALESCE($9, photo_reference),
                            updated_at = now()
                        WHERE user_id = $1
                        """,
                        user_id,
                        p.full_name,
                        p.employee_id,
                        dept_uuid,
                        p.designation,
                        p.courses,
                        p.assigned_students,
                        p.emergency_contact,
                        p.photo_reference,
                    )
                elif user_type == "worker":
                    await conn.execute(
                        """
                        UPDATE worker_profiles SET
                            full_name = COALESCE($2, full_name),
                            employee_id = COALESCE($3, employee_id),
                            department_id = COALESCE($4, department_id),
                            designation = COALESCE($5, designation),
                            job_type = COALESCE($6, job_type),
                            work_area = COALESCE($7, work_area),
                            shift = COALESCE($8, shift),
                            assigned_location_id = COALESCE($9, assigned_location_id),
                            emergency_contact = COALESCE($10, emergency_contact),
                            photo_reference = COALESCE($11, photo_reference),
                            updated_at = now()
                        WHERE user_id = $1
                        """,
                        user_id,
                        p.full_name,
                        p.employee_id,
                        dept_uuid,
                        p.designation,
                        p.job_type,
                        p.work_area,
                        p.shift,
                        loc_uuid,
                        p.emergency_contact,
                        p.photo_reference,
                    )
                elif user_type == "visitor":
                    await conn.execute(
                        """
                        UPDATE visitor_profiles SET
                            full_name = COALESCE($2, full_name),
                            gov_id_type = COALESCE($3, gov_id_type),
                            gov_id_number = COALESCE($4, gov_id_number),
                            visit_purpose = COALESCE($5, visit_purpose),
                            host_person = COALESCE($6, host_person),
                            host_contact = COALESCE($7, host_contact),
                            visit_duration_days = COALESCE($8, visit_duration_days),
                            photo_reference = COALESCE($9, photo_reference),
                            accompanying_count = COALESCE($10, accompanying_count),
                            accompanying_details = COALESCE($11, accompanying_details),
                            updated_at = now()
                        WHERE user_id = $1
                        """,
                        user_id,
                        p.full_name,
                        p.gov_id_type,
                        p.gov_id_number,
                        p.visit_purpose,
                        p.host_person,
                        p.host_contact,
                        p.visit_duration_days,
                        p.photo_reference,
                        p.accompanying_count,
                        p.accompanying_details,
                    )

                has_warden_role = user_type == "warden" or any(
                    role.upper() == "WARDEN" for role in current_user.roles
                )
                is_warden_assignment = (
                    p.hostel_block is not None or p.warden_responsibilities is not None
                )
                if has_warden_role or is_warden_assignment:
                    await conn.execute(
                        """
                        INSERT INTO warden_profiles (
                            user_id, hostel_id, hostel_block, responsibilities, emergency_contact, updated_at
                        ) VALUES ($1, $2, $3, COALESCE($4, 'Hostel Caretaker & Disciplinary Warden'), $5, now())
                        ON CONFLICT (user_id) DO UPDATE SET
                            hostel_id = COALESCE(EXCLUDED.hostel_id, warden_profiles.hostel_id),
                            hostel_block = COALESCE(EXCLUDED.hostel_block, warden_profiles.hostel_block),
                            responsibilities = COALESCE($4, warden_profiles.responsibilities),
                            emergency_contact = COALESCE(EXCLUDED.emergency_contact, warden_profiles.emergency_contact),
                            updated_at = now()
                        """,
                        user_id, hostel_uuid, p.hostel_block, p.warden_responsibilities, p.emergency_contact,
                    )

        updated_user = await self.get_by_id(conn, user_id)
        await audit_service.log(
            conn=conn,
            actor_id=actor_id,
            operation="USER_UPDATED",
            entity_type="user",
            entity_id=str(user_id),
            before_state=current_user.model_dump(),
            after_state=updated_user.model_dump() if updated_user else None,
        )

        await redis_client.invalidate_user_cache(
            user_id,
            email=current_user.email,
            keycloak_sub=current_user.keycloak_user_id,
        )
        return updated_user or current_user

    async def update_status(
        self,
        conn: asyncpg.Connection,
        actor_id: Optional[str],
        user_id: uuid.UUID,
        new_status: str,
        reason: str = "",
    ) -> None:
        valid_statuses = {"active", "suspended", "deactivated"}
        if new_status not in valid_statuses:
            raise ValueError(f"Invalid status: {new_status}")

        current_user = await self.get_by_id(conn, user_id)
        if not current_user:
            raise ValueError("User not found")

        is_active = new_status == "active"

        async with conn.transaction():
            await conn.execute(
                "UPDATE users SET status=$1, updated_at=now() WHERE id=$2",
                new_status,
                user_id,
            )
            # Sync freco
            await conn.execute(
                "UPDATE freco_people SET active=$1, updated_at=now() WHERE external_id=$2",
                is_active,
                user_id,  # external_id is UUID type, pass UUID object directly
            )
            # If deactivating or suspending, unassign or deactivate user RFID
            if not is_active:
                await conn.execute(
                    """
                    UPDATE rfid_cards SET status='inactive', updated_at=now()
                    WHERE id IN (
                        SELECT rfid_card_id FROM user_rfid_cards
                        WHERE user_id=$1 AND unassigned_at IS NULL
                    )
                    """,
                    user_id,
                )
            else:
                # Reactivate currently assigned RFID card if user is activated
                await conn.execute(
                    """
                    UPDATE rfid_cards SET status='active', updated_at=now()
                    WHERE id IN (
                        SELECT rfid_card_id FROM user_rfid_cards
                        WHERE user_id=$1 AND unassigned_at IS NULL
                    )
                    """,
                    user_id,
                )

        # Sync Keycloak enabled status
        if current_user.keycloak_user_id:
            try:
                await keycloak_client.set_user_enabled(current_user.keycloak_user_id, is_active)
            except Exception as e:
                logger.warning("Keycloak status sync failed: %s", e)

        await audit_service.log(
            conn=conn,
            actor_id=actor_id,
            operation=f"USER_{new_status.upper()}",
            entity_type="user",
            entity_id=str(user_id),
            before_state={"status": current_user.status},
            after_state={"status": new_status, "reason": reason},
        )
        await redis_client.invalidate_user_cache(
            user_id,
            email=current_user.email,
            keycloak_sub=current_user.keycloak_user_id,
        )
        await redis_client.delete(f"freco:person:{user_id}")

    async def bulk_transfer_hostel(
        self,
        conn: asyncpg.Connection,
        actor_id: Optional[str],
        user_ids: List[uuid.UUID],
        new_hostel_id: uuid.UUID
    ) -> None:
        if not user_ids:
            return
            
        async with conn.transaction():
            await conn.execute(
                "UPDATE student_profiles SET hostel_id = $1, updated_at = now() WHERE user_id = ANY($2::uuid[])",
                new_hostel_id,
                user_ids
            )
            
            # Log audit for each
            for uid in user_ids:
                await audit_service.log(
                    conn=conn,
                    actor_id=actor_id,
                    operation="USER_UPDATED",
                    entity_type="user",
                    entity_id=str(uid),
                    before_state={"bulk_transfer": True},
                    after_state={"hostel_id": str(new_hostel_id)}
                )
                await redis_client.invalidate_user_cache(uid)


    async def delete_user(self, conn: asyncpg.Connection, actor_id: Optional[str], user_id: uuid.UUID) -> None:
        current_user = await self.get_by_id(conn, user_id)
        if not current_user:
            raise ValueError("User not found")

        # Delete from Keycloak if linked
        if current_user.keycloak_user_id:
            try:
                await keycloak_client.delete_user(current_user.keycloak_user_id)
            except Exception as e:
                logger.warning("Keycloak user deletion failed: %s", e)

        # Delete in DB (cascades)
        await conn.execute("DELETE FROM users WHERE id=$1", user_id)

        await audit_service.log(
            conn=conn,
            actor_id=actor_id,
            operation="USER_DELETED",
            entity_type="user",
            entity_id=str(user_id),
            before_state=current_user.model_dump(),
        )
        await redis_client.invalidate_user_cache(
            user_id,
            email=current_user.email,
            keycloak_sub=current_user.keycloak_user_id,
        )
        await redis_client.delete(f"freco:person:{user_id}")

    async def advance_semesters(self, conn: asyncpg.Connection, actor_id: Optional[str]) -> int:
        result = await self.list_users(conn, user_type="student", status="active", limit=10000)
        updated_count = 0

        for u in result.users:
            if not u.profile or not u.profile.semester:
                continue

            try:
                sem_int = int(u.profile.semester.strip())
            except ValueError:
                continue

            user_uuid = uuid.UUID(u.id)
            if 1 <= sem_int < 8:
                new_sem = str(sem_int + 1)
                req = UpdateUserRequest(profile=ProfileRequest(full_name=u.profile.full_name, semester=new_sem))
                await self.update_user(conn, actor_id, user_uuid, req)
                updated_count += 1
            elif sem_int >= 8:
                await self.update_status(conn, actor_id, user_uuid, "deactivated", "semester_advance_graduation")
                updated_count += 1

        return updated_count

    async def list_departments(self, conn: asyncpg.Connection) -> List[Department]:
        cache_key = "reference:departments"
        cached = await redis_client.get(cache_key)
        if cached is not None and isinstance(cached, list):
            try:
                return [Department.model_validate(d) for d in cached]
            except Exception as e:
                logger.warning("Cache deserialization error for departments: %s", e)

        rows = await conn.fetch("SELECT id, name, code, school FROM departments ORDER BY name")
        result = [
            Department(
                id=str(r["id"]),
                name=r["name"],
                code=r["code"],
                school=r["school"],
            )
            for r in rows
        ]
        await redis_client.set(cache_key, [d.model_dump() for d in result], ex=3600)
        return result

    async def list_hostels(self, conn: asyncpg.Connection) -> List[Hostel]:
        cache_key = "reference:hostels"
        cached = await redis_client.get(cache_key)
        if cached is not None and isinstance(cached, list):
            try:
                return [Hostel.model_validate(h) for h in cached]
            except Exception as e:
                logger.warning("Cache deserialization error for hostels: %s", e)

        rows = await conn.fetch("SELECT id, name, code, capacity FROM hostels ORDER BY name")
        result = [
            Hostel(
                id=str(r["id"]),
                name=r["name"],
                code=r["code"],
                capacity=r["capacity"],
            )
            for r in rows
        ]
        await redis_client.set(cache_key, [h.model_dump() for h in result], ex=3600)
        return result

    async def list_locations(self, conn: asyncpg.Connection) -> List[Dict[str, Any]]:
        cache_key = "reference:locations"
        cached = await redis_client.get(cache_key)
        if cached is not None and isinstance(cached, list):
            return cached

        rows = await conn.fetch("SELECT id, name, type, description FROM locations ORDER BY name")
        result = [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "type": r["type"],
                "description": r["description"] or "",
            }
            for r in rows
        ]
        await redis_client.set(cache_key, result, ex=3600)
        return result

    async def list_courses(
        self,
        conn: asyncpg.Connection,
        school: Optional[str] = None,
        department: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        depts = await self.list_departments(conn)
        target_depts = depts
        if school and school.strip():
            target_depts = [d for d in target_depts if d.school == school.strip()]
        if department and department.strip():
            dept_val = department.strip()
            target_depts = [d for d in target_depts if d.id == dept_val or d.name == dept_val]

        target_dept_ids = [uuid.UUID(d.id) for d in target_depts]

        db_course_rows = []
        if target_dept_ids:
            db_course_rows = await conn.fetch("""
                SELECT DISTINCT
                    d.school,
                    d.id as department_id,
                    d.name as department_name,
                    sp.course
                FROM student_profiles sp
                JOIN departments d ON d.id = sp.department_id
                WHERE d.id = ANY($1::uuid[])
                  AND sp.course IS NOT NULL
                  AND sp.course != ''
                ORDER BY d.school, d.name, sp.course
            """, target_dept_ids)

        course_set = set()
        results: List[Dict[str, Any]] = []

        for r in db_course_rows:
            key = (r["school"], r["department_name"], r["course"])
            if key not in course_set:
                course_set.add(key)
                results.append({
                    "school": r["school"],
                    "department_id": str(r["department_id"]),
                    "department_name": r["department_name"],
                    "course": r["course"],
                })

        for d in target_depts:
            cat_courses = CATALOG_DEPARTMENT_COURSES.get(d.name, [])
            for c in cat_courses:
                key = (d.school, d.name, c)
                if key not in course_set:
                    course_set.add(key)
                    results.append({
                        "school": d.school,
                        "department_id": d.id,
                        "department_name": d.name,
                        "course": c,
                    })

        results.sort(key=lambda x: (x.get("school") or "", x.get("department_name") or "", x.get("course") or ""))
        return results

    async def get_stats(self, conn: asyncpg.Connection) -> Stats:
        cache_key = "dashboard:user_stats"
        cached = await redis_client.get(cache_key)
        if cached is not None and isinstance(cached, dict):
            try:
                return Stats.model_validate(cached)
            except Exception as e:
                logger.warning("Cache deserialization error for user stats: %s", e)

        row = await conn.fetchrow(
            """
            SELECT
                COUNT(*) as total_users,
                COUNT(*) FILTER (WHERE status='active') as active_users,
                COUNT(*) FILTER (WHERE status='suspended') as suspended_users,
                COUNT(*) FILTER (WHERE status='deactivated') as deactivated_users,
                COUNT(*) FILTER (WHERE user_type='student') as students,
                COUNT(*) FILTER (WHERE user_type='faculty') as faculty,
                COUNT(*) FILTER (WHERE user_type='worker') as workers,
                COUNT(*) FILTER (WHERE user_type='visitor') as visitors
            FROM users
            """
        )
        stats = Stats(
            total_users=row["total_users"],
            active_users=row["active_users"],
            suspended_users=row["suspended_users"],
            deactivated_users=row["deactivated_users"],
            students=row["students"],
            faculty=row["faculty"],
            workers=row["workers"],
            visitors=row["visitors"],
        )
        await redis_client.set(cache_key, stats.model_dump(), ex=60)
        return stats

    def _row_to_user(self, r: Any) -> User:
        p = Profile(
            user_id=str(r["id"]),
            full_name=r["full_name"] or "",
            roll_number=r["roll_number"],
            employee_id=r["employee_id"],
            department_id=str(r["department_id"]) if r["department_id"] else None,
            department=r["department"],
            school=r["school"],
            course=r["course"],
            semester=r["semester"],
            designation=r["designation"],
            hostel_flag=r["hostel_flag"] or False,
            hostel_id=str(r["hostel_id"]) if r["hostel_id"] else None,
            emergency_contact=r["emergency_contact"],
            guardian_contact=r["guardian_contact"],
            photo_reference=r["photo_reference"],
            nationality=r["nationality"],
            gov_id_type=r["gov_id_type"],
            gov_id_number=r["gov_id_number"],
            visit_purpose=r["visit_purpose"],
            host_contact=r["host_contact"],
            visit_start=r["visit_start"].isoformat() if r["visit_start"] else None,
            batch=r["batch"] if "batch" in r else None,
            room_number=r["room_number"] if "room_number" in r else None,
            courses=r["courses"] if "courses" in r else None,
            assigned_students=r["assigned_students"] if "assigned_students" in r else None,
            hostel_block=r["hostel_block"] if "hostel_block" in r else None,
            warden_responsibilities=r["warden_responsibilities"] if "warden_responsibilities" in r else None,
            job_type=r["job_type"] if "job_type" in r else None,
            work_area=r["work_area"] if "work_area" in r else None,
            shift=r["shift"] if "shift" in r else None,
            assigned_location_id=str(r["assigned_location_id"]) if "assigned_location_id" in r and r["assigned_location_id"] else None,
            host_person=r["host_person"] if "host_person" in r else None,
            accompanying_count=r["accompanying_count"] if "accompanying_count" in r and r["accompanying_count"] is not None else 0,
            accompanying_details=r["accompanying_details"] if "accompanying_details" in r and r["accompanying_details"] is not None else "",
            updated_at=r["p_updated_at"].isoformat() if r["p_updated_at"] else None,
        )

        return User(
            id=str(r["id"]),
            keycloak_user_id=r["keycloak_user_id"],
            user_type=r["user_type"],
            status=r["status"],
            email=r["email"],
            phone=r["phone"],
            created_at=r["created_at"].isoformat() if r["created_at"] else "",
            updated_at=r["updated_at"].isoformat() if r["updated_at"] else "",
            profile=p,
            roles=[],
            active_rfid=r["active_rfid"],
            has_face_auth=r["has_face_auth"] or False,
        )


user_service = UserService()
