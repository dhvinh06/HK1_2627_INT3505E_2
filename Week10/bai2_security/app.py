from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Callable

import jwt
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from pydantic import ValidationError
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from models import Post, RevokedToken, User, db
from schemas import LoginSchema, PostCreateSchema, PostUpdateSchema

load_dotenv()

DUMMY_PASSWORD_HASH = generate_password_hash("dummy-password-for-timing-equalization")


def _parse_bool(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _format_validation_errors(exc: ValidationError) -> list[dict]:
    return [
        {"field": ".".join(str(part) for part in err.get("loc", ())), "message": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)

    # ------------------------------------------------------------------
    # Layer 1: Secrets & Hardening
    # ------------------------------------------------------------------
    jwt_secret = os.getenv("JWT_SECRET", "")
    if test_config and "JWT_SECRET" in test_config:
        jwt_secret = test_config["JWT_SECRET"]
    if len(jwt_secret) < 32:
        raise RuntimeError("JWT_SECRET must be set via environment variable and be at least 32 characters.")

    app.config["DEBUG"] = False
    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.config["JWT_SECRET"] = jwt_secret
    app.config["ACCESS_TOKEN_TTL"] = int(os.getenv("ACCESS_TOKEN_TTL_SECONDS", "900"))
    app.config["REFRESH_TOKEN_TTL"] = int(os.getenv("REFRESH_TOKEN_TTL_SECONDS", "2592000"))
    app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv("DATABASE_URL", "sqlite:////tmp/social_api.db")
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["REDIS_URL"] = os.getenv("REDIS_URL", "redis://redis:6379/0")
    app.config["FORCE_HTTPS"] = _parse_bool(os.getenv("FORCE_HTTPS"), default=True)

    if test_config:
        app.config.update(test_config)
        app.config["DEBUG"] = False

    db.init_app(app)

    # ------------------------------------------------------------------
    # Layer 2: Security Headers (Flask-Talisman + sensitive Cache-Control)
    # ------------------------------------------------------------------
    Talisman(
        app,
        force_https=app.config["FORCE_HTTPS"],
        strict_transport_security=True,
        strict_transport_security_max_age=31536000,
        strict_transport_security_include_subdomains=True,
        content_security_policy={"default-src": "'none'"},
        frame_options="DENY",
    )

    @app.after_request
    def enforce_extra_security_headers(response):
        # Ensure HSTS is visible even when testing over local HTTP (FORCE_HTTPS=False)
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
        if request.path.startswith("/auth") or request.path.startswith("/posts"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
        return response

    # ------------------------------------------------------------------
    # Layer 3: Rate Limiting (Flask-Limiter + Redis)
    # ------------------------------------------------------------------
    def _extract_bearer_token() -> str | None:
        auth_header = request.headers.get("Authorization", "")
        parts = auth_header.split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1]
        return None

    def client_key() -> str:
        """Rate limit by authenticated user `u:<sub>` if valid JWT, else `ip:<addr>`."""
        token = _extract_bearer_token()
        if token:
            try:
                payload = jwt.decode(
                    token,
                    app.config["JWT_SECRET"],
                    algorithms=["HS256"],
                    options={"require": ["sub", "exp"]},
                )
                sub = payload.get("sub")
                if sub is not None:
                    return f"u:{sub}"
            except jwt.PyJWTError:
                pass
        return f"ip:{get_remote_address()}"

    limiter = Limiter(
        key_func=client_key,
        app=app,
        storage_uri=app.config["REDIS_URL"],
        headers_enabled=True,
        default_limits=["100/hour"],
    )

    # ------------------------------------------------------------------
    # Layer 4: JWT Auth Decorator (HS256 + sub + exp + type + revocation)
    # ------------------------------------------------------------------
    def _issue_token(user: User, token_type: str, ttl_seconds: int) -> str:
        now = datetime.now(timezone.utc)
        payload = {
            "sub": str(user.id),
            "type": token_type,
            "scopes": user.scopes.split(),
            "jti": str(uuid.uuid4()),
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        }
        return jwt.encode(payload, app.config["JWT_SECRET"], algorithm="HS256")

    def jwt_required(fn: Callable | None = None, *, refresh: bool = False):
        def decorator(func: Callable) -> Callable:
            @wraps(func)
            def wrapper(*args, **kwargs):
                token = _extract_bearer_token()
                if not token:
                    return (
                        jsonify({"error": "missing_token", "message": "Authorization Bearer token is required"}),
                        401,
                        {"WWW-Authenticate": "Bearer"},
                    )
                try:
                    payload = jwt.decode(
                        token,
                        app.config["JWT_SECRET"],
                        algorithms=["HS256"],
                        options={"require": ["sub", "exp"]},
                    )
                except jwt.ExpiredSignatureError:
                    return (
                        jsonify({"error": "token_expired", "message": "Token has expired"}),
                        401,
                        {"WWW-Authenticate": 'Bearer error="invalid_token"'},
                    )
                except jwt.InvalidTokenError:
                    return (
                        jsonify({"error": "invalid_token", "message": "Token is invalid"}),
                        401,
                        {"WWW-Authenticate": 'Bearer error="invalid_token"'},
                    )

                expected_type = "refresh" if refresh else "access"
                if payload.get("type") != expected_type:
                    return (
                        jsonify({"error": "wrong_token_type", "message": f"Expected {expected_type} token"}),
                        401,
                        {"WWW-Authenticate": 'Bearer error="invalid_token"'},
                    )

                jti = payload.get("jti")
                if jti and db.session.execute(
                    db.select(RevokedToken).where(RevokedToken.jti == jti)
                ).scalar_one_or_none():
                    return (
                        jsonify({"error": "token_revoked", "message": "Token has been revoked"}),
                        401,
                        {"WWW-Authenticate": 'Bearer error="invalid_token"'},
                    )

                try:
                    g.current_user_id = int(payload["sub"])
                except (TypeError, ValueError):
                    return jsonify({"error": "invalid_token", "message": "Invalid subject claim"}), 401

                g.jwt_payload = payload
                return func(*args, **kwargs)

            return wrapper

        if fn is not None:
            return decorator(fn)
        return decorator

    # ------------------------------------------------------------------
    # Global Error Handlers (never leak stack traces)
    # ------------------------------------------------------------------
    @app.errorhandler(429)
    def handle_rate_limit(err):
        retry_after = None
        if hasattr(err, "get_headers"):
            headers = dict(err.get_headers())
            retry_after = headers.get("Retry-After")
        return jsonify({
            "error": "rate_limit_exceeded",
            "message": "Too many requests. Please slow down and try again later.",
            "detail": str(err.description),
            "retry_after": retry_after,
        }), 429

    @app.errorhandler(HTTPException)
    def handle_http_exception(err: HTTPException):
        return jsonify({
            "error": err.name.lower().replace(" ", "_"),
            "message": err.description,
        }), err.code

    @app.errorhandler(Exception)
    def handle_unexpected_exception(_err: Exception):
        app.logger.exception("Unhandled server error")
        return jsonify({
            "error": "internal_server_error",
            "message": "An unexpected error occurred.",
        }), 500

    # ------------------------------------------------------------------
    # Routes: Health & Auth (from Week 6 OpenAPI)
    # ------------------------------------------------------------------
    @app.get("/healthz")
    @limiter.exempt
    def healthz():
        return jsonify({"status": "ok"}), 200

    @app.post("/auth/login")
    @limiter.limit("5/minute; 20/hour", key_func=lambda: f"ip:{get_remote_address()}")
    def login():
        raw_body = request.get_json(silent=True)
        if not isinstance(raw_body, dict):
            return jsonify({"error": "invalid_json", "message": "JSON object body is required"}), 400
        try:
            body = LoginSchema.model_validate(raw_body)
        except ValidationError as exc:
            return jsonify({
                "error": "validation_error",
                "message": "Invalid login payload",
                "details": _format_validation_errors(exc),
            }), 400

        user = db.session.execute(
            db.select(User).where(User.email == body.email.lower())
        ).scalar_one_or_none()

        # Always run hash comparison to prevent timing-based account enumeration
        password_hash = user.password_hash if user else DUMMY_PASSWORD_HASH
        valid_password = check_password_hash(password_hash, body.password)
        if not user or not valid_password:
            return jsonify({"error": "invalid_credentials", "message": "Invalid email or password"}), 401

        access_token = _issue_token(user, "access", app.config["ACCESS_TOKEN_TTL"])
        refresh_token = _issue_token(user, "refresh", app.config["REFRESH_TOKEN_TTL"])
        return jsonify({
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "Bearer",
            "expires_in": app.config["ACCESS_TOKEN_TTL"],
        }), 200

    @app.post("/auth/refresh")
    @limiter.limit("10/minute")
    @jwt_required(refresh=True)
    def refresh_token():
        user = db.session.get(User, g.current_user_id)
        if not user:
            return jsonify({"error": "invalid_token", "message": "User not found"}), 401
        access_token = _issue_token(user, "access", app.config["ACCESS_TOKEN_TTL"])
        return jsonify({
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": app.config["ACCESS_TOKEN_TTL"],
        }), 200

    @app.post("/auth/logout")
    @limiter.limit("10/minute")
    @jwt_required
    def logout():
        jti = g.jwt_payload.get("jti")
        if jti:
            db.session.add(RevokedToken(jti=jti))
            db.session.commit()
        return jsonify({"message": "Logged out successfully"}), 200

    # ------------------------------------------------------------------
    # Routes: Protected Posts CRUD (Decorator order: @limiter -> @jwt_required)
    # ------------------------------------------------------------------
    @app.get("/posts")
    @limiter.limit("10/minute")
    @jwt_required
    def list_posts():
        posts = db.session.execute(
            db.select(Post).where(
                (Post.visibility == "public") | (Post.author_id == g.current_user_id)
            ).order_by(Post.id.asc())
        ).scalars().all()
        return jsonify({"items": [p.to_dto() for p in posts]}), 200

    @app.post("/posts")
    @limiter.limit("10/minute")
    @jwt_required
    def create_post():
        raw_body = request.get_json(silent=True)
        if not isinstance(raw_body, dict):
            return jsonify({"error": "invalid_json", "message": "JSON object body is required"}), 400
        try:
            body = PostCreateSchema.model_validate(raw_body)
        except ValidationError as exc:
            return jsonify({
                "error": "validation_error",
                "message": "Invalid post payload",
                "details": _format_validation_errors(exc),
            }), 400

        post = Post(
            author_id=g.current_user_id,
            content=body.content,
            visibility=body.visibility,
        )
        db.session.add(post)
        db.session.commit()
        return jsonify(post.to_dto()), 201

    @app.get("/posts/<int:post_id>")
    @limiter.limit("10/minute")
    @jwt_required
    def get_post(post_id: int):
        if post_id < 1:
            return jsonify({"error": "invalid_id", "message": "Post id must be >= 1"}), 400
        scopes = g.jwt_payload.get("scopes", [])
        if "posts:read" not in scopes:
            return jsonify({"error": "insufficient_scope", "message": "Missing scope posts:read"}), 403

        post = db.session.get(Post, post_id)
        # Anti-BOLA (OWASP API1): return 404 for private posts owned by another user
        if not post or (post.visibility == "private" and post.author_id != g.current_user_id):
            return jsonify({"error": "not_found", "message": "Post not found"}), 404
        return jsonify(post.to_dto()), 200

    @app.put("/posts/<int:post_id>")
    @limiter.limit("10/minute")
    @jwt_required
    def update_post(post_id: int):
        raw_body = request.get_json(silent=True)
        if not isinstance(raw_body, dict):
            return jsonify({"error": "invalid_json", "message": "JSON object body is required"}), 400
        try:
            body = PostUpdateSchema.model_validate(raw_body)
        except ValidationError as exc:
            return jsonify({
                "error": "validation_error",
                "message": "Invalid update payload",
                "details": _format_validation_errors(exc),
            }), 400

        if body.content is None and body.visibility is None:
            return jsonify({"error": "validation_error", "message": "At least one field is required"}), 400

        post = db.session.get(Post, post_id)
        if not post or post.author_id != g.current_user_id:
            return jsonify({"error": "not_found", "message": "Post not found"}), 404

        if body.content is not None:
            post.content = body.content
        if body.visibility is not None:
            post.visibility = body.visibility
        db.session.commit()
        return jsonify(post.to_dto()), 200

    @app.delete("/posts/<int:post_id>")
    @limiter.limit("10/minute")
    @jwt_required
    def delete_post(post_id: int):
        post = db.session.get(Post, post_id)
        if not post or post.author_id != g.current_user_id:
            return jsonify({"error": "not_found", "message": "Post not found"}), 404
        db.session.delete(post)
        db.session.commit()
        return jsonify({"deleted": post_id}), 200

    # ------------------------------------------------------------------
    # Initialize DB & Seed Demo Users/Posts (idempotent)
    # ------------------------------------------------------------------
    with app.app_context():
        db.create_all()
        if db.session.execute(db.select(User)).first() is None:
            an = User(
                email="an@vnu.edu.vn",
                password_hash=generate_password_hash("Password123!"),
                scopes="posts:read posts:write",
            )
            binh = User(
                email="binh@vnu.edu.vn",
                password_hash=generate_password_hash("Password123!"),
                scopes="posts:read posts:write",
            )
            db.session.add_all([an, binh])
            db.session.flush()
            db.session.add_all([
                Post(author_id=an.id, content="Hello SOA Week 10 (public post)", visibility="public"),
                Post(author_id=an.id, content="An's private draft", visibility="private"),
                Post(author_id=binh.id, content="Binh's secret note", visibility="private"),
            ])
            db.session.commit()

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")), debug=False)
