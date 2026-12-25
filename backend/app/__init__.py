import os

from flask import Flask
from flask_cors import CORS
from .security import init_security

def create_app():
    app = Flask(__name__)
    init_security(app)
    app.config["REVENUE_CONSOLE_PUBLIC_URL"] = os.environ.get("REVENUE_CONSOLE_PUBLIC_URL", "")

    # Configure CORS
    CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173", "http://10.201.59.16:5173",
                     "https://sm.anvayabali.com"]
    CORS(app, resources={
        r"/api/*": {
            "origins": CORS_ORIGINS,
            "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            "allow_headers": ["Content-Type", "Authorization", "Accept", "X-CSRF-Token"],
            "supports_credentials": True,
            "expose_headers": ["Content-Type", "Authorization"]
        },
        # The OAuth token/registration endpoints aren't cookie-authenticated (a
        # client's token exchange may run from browser JS rather than its own
        # backend), so an open origin policy here grants nothing beyond what an
        # unauthenticated POST can already do - no credentials flag needed.
        r"/oauth/token": {"origins": "*", "methods": ["POST", "OPTIONS"]},
        r"/oauth/register": {"origins": "*", "methods": ["POST", "OPTIONS"]},
    })
    print(f"CORS origins configured: {CORS_ORIGINS}")
    
    # Register blueprints here
    from .routes import main
    from .routes import database_routes
    from .routes import pipeline_routes
    from .routes import auth_routes
    from .routes import pms_fast_routes
    from .routes import fast_pipeline_routes
    from .routes import dedge_auth_routes
    from .routes import bar_hold_routes
    from .routes import allotment_hold_routes
    from .routes import stop_sale_routes
    from .routes import rms_routes
    from .routes import admin_routes
    from .routes import season_calendar_routes
    from .routes import events_calendar_routes
    from .routes import allotment_rules_routes
    from .routes import promotions_routes
    from .routes import users_routes
    from .routes import mcp_keys_routes
    from .routes import oauth_routes
    from . import forecast_beta
    app.register_blueprint(main.bp)
    app.register_blueprint(database_routes.bp)
    app.register_blueprint(pipeline_routes.bp)
    app.register_blueprint(auth_routes.bp)
    app.register_blueprint(pms_fast_routes.bp)
    app.register_blueprint(fast_pipeline_routes.bp)
    app.register_blueprint(dedge_auth_routes.bp)
    app.register_blueprint(bar_hold_routes.bp)
    app.register_blueprint(allotment_hold_routes.bp)
    app.register_blueprint(stop_sale_routes.bp)
    app.register_blueprint(rms_routes.bp)
    app.register_blueprint(admin_routes.bp)
    app.register_blueprint(season_calendar_routes.bp)
    app.register_blueprint(events_calendar_routes.bp)
    app.register_blueprint(allotment_rules_routes.bp)
    app.register_blueprint(promotions_routes.bp)
    app.register_blueprint(users_routes.bp)
    app.register_blueprint(mcp_keys_routes.bp)
    app.register_blueprint(oauth_routes.bp)

    if forecast_beta.ENABLED:
        from .routes import forecast_beta_routes
        app.register_blueprint(forecast_beta_routes.bp)

    return app