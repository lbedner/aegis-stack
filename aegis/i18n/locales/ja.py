"""Japanese locale — 日本語メッセージ定義."""

MESSAGES: dict[str, str] = {
    # ── バリデーション ─────────────────────────────────────────────────
    "validation.invalid_name": (
        "プロジェクト名が不正です。英字・数字・ハイフン・アンダースコアのみ使用可能です。"
    ),
    "validation.reserved_name": "「{name}」は予約名のため使用できません。",
    "validation.inference_runs_nothing": "inference[no_chat] runs no chat model server, and with no other server it runs nothing: add one (embeddings, kokoro_fastapi or speaches), or leave the inference component out.",
    "validation.rag_no_embedder": "RAG is set to embed through a server (embed_server), and this stack would have nothing to embed with: no embeddings server, no Ollama and no OpenAI provider. Add inference[embeddings], or keep the model in the app (embed_in_process).",
    "validation.local_provider_engine": "AIプロバイダー {providers} には同名の inference コンポーネントのエンジンが必要です。ここでのエンジンは「{engine}」です。",
    "validation.ai_db_engine_mismatch": "Cannot use AI storage backend '{backend}': the project's database engine is '{engine}'. They must match.",
    "validation.name_too_long": "プロジェクト名が長すぎます。最大50文字です。",
    "validation.invalid_python": (
        "Python バージョン「{version}」は不正です。対応バージョン：{supported}"
    ),
    "validation.unknown_service": "不明なサービス：{name}",
    "validation.unknown_services": "不明なサービス：{names}",
    "validation.evals_needs_pydantic_ai": "ai[evals] needs Pydantic AI: its harness scores Pydantic AI tool calls, which {framework} does not record",
    "validation.evals_needs_database": "ai[evals] needs a database: its datasets and runs are rows (add sqlite or postgres, e.g. ai[sqlite, evals])",
    "validation.unknown_component": "不明なコンポーネント：{name}",
    # ── init コマンド ──────────────────────────────────────────────────
    "init.title": "Aegis Stack プロジェクト初期化",
    "init.location": "パス：",
    "init.template_version": "テンプレートバージョン：",
    "init.dir_exists": "ディレクトリ「{path}」は既に存在します",
    "init.dir_exists_hint": "--force で上書きするか、別の名前を指定してください",
    "init.overwriting": "既存ディレクトリを上書き中：{path}",
    "init.services_require": "サービスに必要なコンポーネント：{components}",
    "init.compat_errors": "サービスとコンポーネントの互換性エラー：",
    "init.suggestion_add": "提案：不足コンポーネントを追加 --components {components}",
    "init.suggestion_remove": (
        "または --components を外してサービスの依存を自動追加させてください。"
    ),
    "init.suggestion_interactive": (
        "対話モードを使えば、依存関係を自動で解決できます。"
    ),
    "init.auto_detected_scheduler": ("自動検出：スケジューラは {backend} で永続化"),
    "init.auto_added_deps": "依存を自動追加：{deps}",
    "init.auto_added_by_services": "サービスにより自動追加：",
    "init.required_by": "（{services} が必要とするコンポーネント）",
    "init.config_title": "プロジェクト設定",
    "init.config_name": "名前：",
    "init.config_core": "コア：",
    "init.config_infra": "インフラ：",
    "init.config_web_frontend": "Web frontend:",
    "init.config_services": "サービス：",
    "init.component_files": "コンポーネントファイル：",
    "init.entrypoints": "エントリーポイント：",
    "init.worker_queues": "ワーカーキュー：",
    "init.dependencies": "インストール予定の依存パッケージ：",
    "init.confirm_create": "このプロジェクトを作成しますか？",
    "init.cancelled": "プロジェクト作成をキャンセルしました",
    "init.removing_dir": "既存ディレクトリを削除中：{path}",
    "init.creating": "プロジェクトを作成中：{name}",
    "init.error": "プロジェクト作成エラー：{error}",
    "init.replay_hint": "このスタックはいつでも再生成できます：",
    # ── 対話モード：セクション見出し ───────────────────────────────────
    "interactive.component_selection": "コンポーネント選択",
    "interactive.service_selection": "サービス選択",
    "interactive.core_included": (
        "コアコンポーネント（{components}）は自動的に含まれます"
    ),
    "interactive.infra_header": "インフラコンポーネント：",
    "interactive.services_intro": (
        "サービスはアプリケーションにビジネスロジック機能を提供します。"
    ),
    # ── コンポーネント説明 ──────────────────────────────────────────────
    "component.backend": "FastAPI バックエンドサーバー",
    "component.frontend": "Flet フロントエンドインターフェース",
    "component.redis": "Redis キャッシュ＆メッセージブローカー",
    "component.worker": "バックグラウンドタスク処理（arq・Dramatiq・TaskIQ）",
    "component.scheduler": "定期タスク実行基盤",
    "component.database": "SQLModel ORM 付きデータベース（SQLite / PostgreSQL）",
    "component.ingress": "Traefik リバースプロキシ＆ロードバランサー",
    "component.observability": "Logfire による監視・トレース・メトリクス",
    "component.inference": "Local AI models via Ollama, llama.cpp or Splash, speech via Kokoro, hearing via speaches, embeddings via llama.cpp",
    "component.secrets": "Encrypted credential store (keys editable, live)",
    "component.deploy": "デプロイ先 (Docker Compose)、Overseer が参照",
    "component.mcp": "MCP server: an outside assistant reads the app's tools",
    "component.browser": "Remote-driven browser (Playwright server)",
    "component.runner": "Work the app sends out to a coding agent: a queue of runs, and a runner on any machine with the repository that answers them",
    "component.storage": "S3 object storage, SeaweedFS in dev",
    "component.htmx": "Server-rendered htmx web frontend",
    # ── サービス説明 ────────────────────────────────────────────────────
    "service.auth": "JWT トークンによるユーザー認証・認可",
    "service.ai": "マルチフレームワーク対応 AI チャットボットサービス",
    "service.comms": "メール・SMS・音声のコミュニケーションサービス",
    "service.documents": "Document store: keep the paper, deduped and findable",
    "service.research": "Outside posts and threads, collected by saved searches",
    "service.tracker": "GitHub milestones and issues, kept in the app's own tables",
    "service.meetings": "A bot that joins calls and keeps the transcript",
    "service.blog": "下書き、公開、タグに対応した Markdown ブログ",
    "service.insights": "Adoption metrics and analytics with automated data collection",
    "service.payment": "Payment processing with Stripe (checkout, subscriptions, webhooks)",
    "service.finance": "Personal finance aggregation (accounts, transactions, net worth, import)",
    # ── 対話モード：コンポーネントプロンプト ────────────────────────────
    "interactive.add_prompt": "{name} を追加しますか？ {description}",
    "interactive.add_with_redis": "{name} を追加しますか？ {description}（Redis も自動追加）",
    "interactive.worker_configured": "ワーカー（{backend} バックエンド）を設定済み",
    # ── 対話モード：スケジューラ ────────────────────────────────────────
    "interactive.scheduler_persistence": "スケジューラの永続化：",
    "interactive.persist_prompt": (
        "ジョブを永続化しますか？（ジョブ履歴の保存、再起動後の復旧が可能になります）"
    ),
    "interactive.scheduler_db_configured": "スケジューラ + {engine} データベース設定済み",
    "interactive.bonus_backup": "ボーナス：データベースバックアップジョブを追加",
    "interactive.backup_desc": (
        "毎日 2:00 AM にデータベースをバックアップするジョブを含みます"
    ),
    # ── 対話モード：データベースエンジン ────────────────────────────────
    "interactive.db_engine_label": "{context} データベースエンジン：",
    "interactive.db_select": "データベースエンジンを選択：",
    "interactive.db_sqlite": "SQLite — シンプルなファイルベース（開発向け）",
    "interactive.db_postgres": ("PostgreSQL — 本番対応、マルチコンテナ対応"),
    "interactive.db_reuse": "既に選択済みのデータベースを使用：{engine}",
    "interactive.db_provider_select": "PostgreSQL のホストを選択：",
    "interactive.db_provider_container": (
        "ローカルコンテナ - Docker 上の postgres:16（開発・本番）"
    ),
    "interactive.db_provider_neon": (
        "Neon - サーバーレス Postgres（本番はクラウド、開発はローカルコンテナ）"
    ),
    # ── 対話モード：ワーカーバックエンド ────────────────────────────────
    "interactive.worker_label": "ワーカーバックエンド：",
    "interactive.worker_select": "ワーカーバックエンドを選択：",
    "interactive.worker_arq": "arq — 非同期・軽量（デフォルト）",
    "interactive.worker_dramatiq": (
        "Dramatiq — プロセスベース、CPU 負荷の高い処理に最適"
    ),
    "interactive.worker_taskiq": (
        "TaskIQ — 非同期、フレームワーク型でキュー別ブローカー対応"
    ),
    # ── 対話モード：認証 ───────────────────────────────────────────────
    "interactive.auth_header": "認証サービス：",
    "interactive.auth_level_label": "認証レベル：",
    "interactive.auth_select": "認証の種類を選択してください：",
    "interactive.auth_basic": "ベーシック — メール＆パスワードログイン",
    "interactive.auth_rbac": "ロール付き — ＋ロールベースアクセス制御（実験的）",
    "interactive.auth_org": "組織付き — ＋マルチテナント対応（実験的）",
    "interactive.auth_selected": "認証レベルを選択：{level}",
    "interactive.auth_db_required": "データベースが必要：",
    "interactive.auth_db_reason": (
        "認証にはユーザー情報を保存するデータベースが必要です"
    ),
    "interactive.auth_db_details": "（ユーザーアカウント、セッション、JWT トークン）",
    "interactive.auth_db_already": "データベースコンポーネントは選択済みです",
    "interactive.auth_db_confirm": "データベースコンポーネントを追加しますか？",
    "interactive.auth_cancelled": "認証サービスをキャンセルしました",
    "interactive.auth_db_configured": "認証 + データベース設定済み",
    # ── 対話モード：AI サービス ─────────────────────────────────────────
    "interactive.ai_header": "AI ＆機械学習サービス：",
    "interactive.ai_framework_label": "AI フレームワーク選択：",
    "interactive.ai_framework_intro": "AI フレームワークを選んでください：",
    "interactive.ai_pydanticai": (
        "PydanticAI — 型安全で Python らしい AI フレームワーク（推奨）"
    ),
    "interactive.ai_langchain": (
        "LangChain — 豊富なインテグレーションを備えた人気フレームワーク"
    ),
    "interactive.ai_use_pydanticai": "PydanticAI を使用しますか？（推奨）",
    "interactive.ai_selected_framework": "選択されたフレームワーク：{framework}",
    "interactive.ai_tracking_context": "AI 利用状況トラッキング",
    "interactive.ai_tracking_label": "LLM 利用状況トラッキング：",
    "interactive.ai_tracking_prompt": (
        "利用状況トラッキングを有効にしますか？（トークン数、コスト、会話履歴）"
    ),
    "interactive.ai_sync_label": "LLM カタログ同期：",
    "interactive.ai_sync_desc": (
        "同期すると OpenRouter/LiteLLM API から最新モデル情報を取得します"
    ),
    "interactive.ai_sync_time": ("ネットワーク接続が必要で、約30〜60秒かかります"),
    "interactive.ai_sync_prompt": "プロジェクト生成時に LLM カタログを同期しますか？",
    "interactive.ai_sync_will": "プロジェクト生成後に LLM カタログを同期します",
    "interactive.ai_sync_skipped": (
        "LLM 同期をスキップ — 静的フィクスチャデータが使用されます"
    ),
    "interactive.ai_provider_label": "AI プロバイダー選択：",
    "interactive.ai_provider_intro": (
        "利用する AI プロバイダーを選択してください（複数選択可）"
    ),
    "interactive.ai_provider_options": "プロバイダー一覧：",
    "interactive.ai_provider_recommended": "（推奨）",
    "interactive.ai_provider.public": "LLM7.io - Free public endpoint (No API key)",
    "interactive.ai_provider.openai": "OpenAI — GPT モデル（有料）",
    "interactive.ai_provider.anthropic": "Anthropic — Claude モデル（有料）",
    "interactive.ai_provider.google": "Google — Gemini モデル（無料枠あり）",
    "interactive.ai_provider.groq": "Groq — 高速推論（無料枠あり）",
    "interactive.ai_provider.mistral": "Mistral — オープンモデル（ほぼ有料）",
    "interactive.ai_provider.cohere": "Cohere — エンタープライズ向け（無料枠あり）",
    "interactive.ai_provider.ollama": "Ollama — ローカル推論（無料）",
    "interactive.ai_no_providers": (
        "プロバイダーが未選択のため、推奨デフォルトを追加します..."
    ),
    "interactive.ai_selected_providers": "選択されたプロバイダー：{providers}",
    "interactive.ai_deps_optimized": ("選択内容に合わせて依存パッケージを最適化します"),
    "interactive.ai_ollama_label": "ローカルモデルサーバー：",
    "interactive.ai_ollama_intro": "ローカルモデルサーバー（Ollama または llama.cpp）をどこで実行しますか？",
    "interactive.ai_ollama_host": "ホスト — ローカルで動作中のサーバーに接続（Mac/Windows 向け）",
    "interactive.ai_ollama_docker": "Docker — Docker コンテナで実行（Linux/デプロイ向け）",
    "interactive.ai_ollama_host_prompt": "ホストのサーバーに接続しますか？（Mac/Windows 推奨）",
    "interactive.ai_ollama_host_ok": "アプリは host.docker.internal 経由で接続します",
    "interactive.ai_ollama_host_hint": "起動していることを確認：ollama serve または llama-server",
    "interactive.ai_ollama_docker_ok": "そのサービスが docker-compose.yml に追加されます",
    "interactive.ai_ollama_docker_hint": (
        "注意：初回起動時はモデルのダウンロードに時間がかかります"
    ),
    "interactive.inference_speech": "Run a speech server (Kokoro-FastAPI) beside it, for ai[voice]?",
    "interactive.inference_hearing": "Run a hearing server (speaches) beside it, for ai[voice]?",
    "interactive.inference_embeddings": "Run an embeddings server (llama.cpp) beside it, for RAG?",
    "interactive.ai_rag_label": "RAG（検索拡張生成）：",
    "interactive.ai_rag_prompt": (
        "ドキュメントインデックスとセマンティック検索の RAG を有効にしますか？"
    ),
    "interactive.ai_rag_enabled": "RAG 有効化済み（ChromaDB ベクトルストア使用）",
    "interactive.ai_rag_embed": "Embed with {embedder}, so the app holds no embedding model (and no torch)?",
    "interactive.ai_rag_embed_server": "an embeddings server (its own container)",
    "interactive.ai_voice_label": "音声（テキスト読み上げ＆音声認識）：",
    "interactive.ai_voice_prompt": (
        "音声機能を有効にしますか？（TTS / STT による音声対話）"
    ),
    "interactive.ai_voice_enabled": "音声機能有効化済み（TTS / STT 対応）",
    "interactive.ai_db_already": "データベース選択済み — 利用状況トラッキング有効",
    "interactive.ai_db_added": "データベース（{backend}）を追加（利用状況トラッキング用）",
    "interactive.ai_configured": "AI サービス設定完了",
    # ── 共通：バリデーション ────────────────────────────────────────────
    "shared.not_copier_project": "プロジェクト {path} は Copier で生成されていません。",
    "shared.copier_only": (
        "'aegis {command}' コマンドは Copier 生成プロジェクトでのみ使用できます。"
    ),
    "shared.regenerate_hint": (
        "コンポーネントを追加するには、新しいコンポーネントを含めてプロジェクトを再生成してください。"
    ),
    "shared.git_not_initialized": "プロジェクトは git リポジトリ内にありません",
    "shared.git_required": "Copier の更新には変更追跡のため git が必要です",
    "shared.git_init_hint": (
        "'aegis init' で作成されたプロジェクトは自動で git 初期化されるはずです"
    ),
    "shared.git_manual_init": (
        "手動で作成した場合は次を実行してください："
        "git init && git add . && git commit -m 'Initial commit'"
    ),
    "shared.empty_component": "コンポーネント名を空にすることはできません",
    "shared.empty_service": "サービス名を空にすることはできません",
    # ── 共通：次のステップ／レビュー ──────────────────────────────────
    "shared.next_steps": "次のステップ：",
    "shared.next_rebuild": "   まず、新しい依存関係のためにイメージを再ビルド: make rebuild",
    "shared.next_make_check": "   1. 'make check' で更新を検証",
    "shared.next_test": "   2. アプリケーションをテスト",
    "shared.next_commit": "   3. 変更をコミット：git add . && git commit",
    "shared.review_header": "変更を確認：",
    "shared.review_docker": "   git diff docker-compose.yml",
    "shared.review_pyproject": "   git diff pyproject.toml",
    "shared.operation_cancelled": "操作をキャンセルしました",
    "shared.interactive_ignores_args": (
        "警告：--interactive フラグはコンポーネント引数を無視します"
    ),
    "shared.no_components_selected": "コンポーネントが選択されていません",
    "shared.no_services_selected": "サービスが選択されていません",
    # ── add コマンド ───────────────────────────────────────────────────
    "add.title": "Aegis Stack — コンポーネント追加",
    "add.project": "プロジェクト：{path}",
    "add.error_no_args": (
        "エラー：コンポーネント引数が必要です（または --interactive を使用）"
    ),
    "add.usage_hint": "使い方：aegis add scheduler,worker",
    "add.interactive_hint": "または：aegis add --interactive",
    "add.auto_added_deps": "依存を自動追加：{deps}",
    "add.validation_failed": "コンポーネントバリデーション失敗：{error}",
    "add.load_config_failed": "プロジェクト設定の読み込み失敗：{error}",
    "add.already_enabled": "有効化済み：{components}",
    "add.all_enabled": "要求されたコンポーネントはすべて有効化済みです！",
    "add.components_to_add": "追加するコンポーネント：",
    "add.scheduler_backend": "スケジューラバックエンド：{backend}",
    "add.confirm": "これらのコンポーネントを追加しますか？",
    "add.updating": "プロジェクトを更新中...",
    "add.adding": "{component} を追加中...",
    "add.added_files": "{count} ファイル追加",
    "add.skipped_files": "{count} ファイルスキップ（既存）",
    "add.plugins_rerendered": "Re-rendered installed plugin(s) for the new component: {names}",
    "add.specs_need_update": "These already-installed parts branch on this component and still carry their old branch: {names}",
    "add.specs_need_update_hint": "Run 'aegis update' to re-render them.",
    "add.success": "コンポーネント追加完了！",
    "add.failed_component": "{component} の追加失敗：{error}",
    "add.failed": "コンポーネント追加失敗：{error}",
    "add.plugin_installing": "Installing plugin: {name}",
    "add.plugin_confirm": "Add plugin {name} to this project?",
    "add.plugin_success": "Plugin {name} installed.",
    "add.invalid_format": "不正なコンポーネント形式：{error}",
    "add.bracket_override": (
        "ブラケット構文 'scheduler[{engine}]' は --backend {backend} を上書きします"
    ),
    "add.invalid_scheduler_backend": "不正なスケジューラバックエンド：'{backend}'",
    "add.invalid_worker_backend": "Invalid worker backend: '{backend}'",
    "add.valid_backends": "有効なオプション：{options}",
    "add.postgres_coming": "注意：PostgreSQL 対応は今後のリリースで追加予定です",
    "add.auto_added_db": "スケジューラ永続化のためデータベースコンポーネントを自動追加",
    "add.generated_migration": "マイグレーションを生成しました: {name}",
    "add.scheduler_db_engine_mismatch": "スケジューラバックエンド '{backend}' は使用できません。プロジェクトのデータベースエンジンは '{engine}' です。両者は一致する必要があります。",
    # ── remove コマンド ────────────────────────────────────────────────
    "remove.title": "Aegis Stack — コンポーネント削除",
    "remove.project": "プロジェクト：{path}",
    "remove.error_no_args": (
        "エラー：コンポーネント引数が必要です（または --interactive を使用）"
    ),
    "remove.usage_hint": "使い方：aegis remove scheduler,worker",
    "remove.interactive_hint": "または：aegis remove --interactive",
    "remove.no_selected": "削除対象のコンポーネントが選択されていません",
    "remove.validation_failed": "コンポーネントバリデーション失敗：{error}",
    "remove.load_config_failed": "プロジェクト設定の読み込み失敗：{error}",
    "remove.cannot_remove_core": "コアコンポーネントは削除できません：{component}",
    "remove.not_enabled": "未有効：{components}",
    "remove.nothing_to_remove": "削除対象のコンポーネントがありません！",
    "remove.auto_remove_redis": (
        "Redis を自動削除（単独機能なし、ワーカー専用のため）"
    ),
    "remove.scheduler_persistence_warn": "重要：スケジューラ永続化に関する警告",
    "remove.scheduler_persistence_detail": (
        "スケジューラは SQLite でジョブを永続化しています。"
    ),
    "remove.scheduler_db_remains": (
        "data/scheduler.db のデータベースファイルは残ります。"
    ),
    "remove.scheduler_keep_hint": (
        "ジョブ履歴を保持：データベースコンポーネントはそのままにしてください"
    ),
    "remove.scheduler_remove_hint": (
        "すべてのデータを削除：データベースコンポーネントも一緒に削除してください"
    ),
    "remove.components_to_remove": "削除するコンポーネント：",
    "remove.warning_delete": (
        "警告：コンポーネントのファイルがプロジェクトから削除されます！"
    ),
    "remove.commit_hint": "変更を git にコミット済みか確認してください。",
    "remove.confirm": "これらのコンポーネントを削除しますか？",
    "remove.removing_all": "コンポーネントを削除中...",
    "remove.removing": "{component} を削除中...",
    "remove.removed_files": "{count} ファイル削除",
    "remove.failed_component": "{component} の削除失敗：{error}",
    "remove.success": "コンポーネント削除完了！",
    "remove.failed": "コンポーネント削除失敗：{error}",
    "remove.plugin_removing": "Removing plugin: {name}",
    "remove.plugin_confirm": "Remove plugin {name} from this project?",
    "remove.plugin_success": "Plugin {name} removed.",
    "remove.still_required": "Cannot remove {name}: still required by {dependents}",
    "remove.unused_components": (
        "Nothing left in this stack uses: {components}. Left in place."
    ),
    "remove.unused_remove_hint": ("Remove with: aegis remove {components}"),
    "remove.still_required_hint": "Remove dependents first, or pass --force to override.",
    "remove.forcing_required": "Forcing removal of {name}, still required by {dependents}",
    # ── 手動アップデーター ──────────────────────────────────────────────
    "updater.processing_files": "{count} コンポーネントファイルを処理中...",
    "updater.drop_revision_failed": "Could not write the revision dropping {name}'s tables: {error}\n   Once the app starts, run: uv run python -m app.cli.migrate_drop remove_{name}",
    "updater.env_note": "Commented out when {name} was removed: no longer a setting.",
    "updater.env_retired": "Commented out in .env (no longer settings): {keys}",
    "updater.updating_shared": "共通テンプレートファイルを更新中...",
    "updater.shared_preserved": "ローカルの変更を保持しました（再生成をスキップ、手動でマージしてください）: {file}",
    "updater.shared_merged": "テンプレートの変更をカスタマイズ済みファイルにマージしました: {file}",
    "updater.shared_conflict": "マージ競合（マーカーを書き込みました、手動で解決してください）: {file}",
    "updater.running_postgen": "生成後タスクを実行中...",
    "updater.deps_synced": "依存パッケージ同期完了（uv sync）",
    "updater.code_formatted": "コード整形完了（make fix）",
    "migrations.unformatted": "New migrations could not be formatted; run make fix.",
    # ── プロジェクトマップ ──────────────────────────────────────────────
    "projectmap.new": "新規",
    # ── 生成後：セットアップ ───────────────────────────────────────────
    "postgen.setup_start": "プロジェクト環境をセットアップ中...",
    "postgen.deps_installing": "uv で依存パッケージをインストール中...",
    "postgen.deps_success": "依存パッケージのインストール完了",
    "postgen.deps_failed": "プロジェクト生成失敗：依存パッケージのインストールに失敗",
    "postgen.deps_failed_detail": (
        "生成されたファイルはそのまま残りますが、プロジェクトは使用できない状態です。"
    ),
    "postgen.deps_failed_hint": (
        "依存の問題（Python バージョンの互換性を確認）を修正して再試行してください。"
    ),
    "postgen.deps_warn_failed": "警告：依存パッケージのインストールに失敗",
    "postgen.deps_manual": "プロジェクト作成後に手動で 'uv sync' を実行してください",
    "postgen.deps_timeout": (
        "警告：依存インストールがタイムアウト — 手動で 'uv sync' を実行してください"
    ),
    "postgen.deps_uv_missing": "警告：PATH に uv が見つかりません",
    "postgen.deps_uv_install": "先に uv をインストール：https://github.com/astral-sh/uv",
    "postgen.deps_warn_error": "警告：依存パッケージのインストール失敗：{error}",
    "postgen.env_setup": "環境設定をセットアップ中...",
    "postgen.encryption_key_created": "Generated ENCRYPTION_KEY in .env for stored secrets (keep it: changing it makes them unreadable)",
    "postgen.env_created": ".env.example から環境ファイルを作成",
    "postgen.env_exists": "環境ファイルは既に存在します",
    "postgen.env_missing": "警告：.env.example ファイルが見つかりません",
    "postgen.env_error": "警告：環境セットアップ失敗：{error}",
    "postgen.env_manual": ".env.example を .env に手動でコピーしてください",
    # ── 生成後：データベース／マイグレーション ──────────────────────────
    "postgen.db_setup": "データベーススキーマをセットアップ中...",
    "postgen.db_success": "データベーステーブルの作成完了",
    "postgen.db_alembic_missing": "警告：Alembic 設定ファイルが見つかりません：{path}",
    "postgen.db_alembic_hint": (
        "データベースマイグレーションをスキップします。"
        "設定ファイルを確認し、手動で 'alembic upgrade head' を実行してください。"
    ),
    "postgen.db_failed": "警告：データベースマイグレーションのセットアップに失敗",
    "postgen.db_in_use": "プロジェクトのコンテナが data/app.db を開いています。ここからマイグレーションすると、再起動するまでコンテナは壊れたコピーを読むことになります。スタックを停止し（make stop）、もう一度実行してから起動してください（make serve-bg）。",
    "postgen.revisions_failed": "モデルからリビジョンを生成できませんでした",
    "postgen.db_manual": "プロジェクト作成後に手動で 'alembic upgrade head' を実行してください",
    "postgen.db_timeout": (
        "警告：マイグレーションがタイムアウト — 手動で 'alembic upgrade head' を実行してください"
    ),
    "postgen.db_error": "警告：マイグレーションセットアップ失敗：{error}",
    # ── 生成後：LLM フィクスチャ／同期 ─────────────────────────────────
    "postgen.llm_seeding": "LLM フィクスチャをシード中...",
    "postgen.llm_seed_success": "LLM フィクスチャのシード完了",
    "postgen.llm_seed_failed": "警告：LLM フィクスチャのシードに失敗",
    "postgen.llm_seed_manual": ("フィクスチャローダーを実行して手動でシードできます"),
    "postgen.llm_seed_timeout": "警告：LLM フィクスチャシードがタイムアウト",
    "postgen.llm_seed_error": "警告：LLM フィクスチャシード失敗：{error}",
    "postgen.llm_syncing": "外部 API から LLM カタログを同期中...",
    "postgen.llm_sync_success": "LLM カタログの同期完了",
    "postgen.llm_sync_failed": "警告：LLM カタログの同期に失敗",
    "postgen.llm_sync_manual": (
        "手動で '{slug} llm sync' を実行してカタログを更新してください"
    ),
    "postgen.llm_sync_timeout": "警告：LLM カタログ同期がタイムアウト",
    "postgen.llm_sync_error": "警告：LLM カタログ同期失敗：{error}",
    # ── 生成後：フォーマット ───────────────────────────────────────────
    "postgen.format_timeout": (
        "警告：フォーマットがタイムアウト — 手動で 'make fix' を実行してください"
    ),
    "postgen.format_error": "警告：自動フォーマットをスキップ：{error}",
    "postgen.format_error_manual": "手動で 'make fix' を実行してコードを整形してください",
    "postgen.format_start": "生成コードを自動フォーマット中...",
    "postgen.format_success": "コードフォーマット完了",
    "postgen.format_partial": (
        "一部フォーマットの問題がありますが、プロジェクトは作成しました"
    ),
    "postgen.format_manual": "残りの問題は手動で 'make fix' を実行して解決してください",
    "postgen.format_hint": "準備ができたら 'make fix' でコードを整形してください",
    "postgen.llm_sync_skipped": "LLM カタログ同期をスキップ",
    "postgen.llm_fixtures_outdated": "静的フィクスチャデータを読み込み（古い可能性あり）",
    "postgen.llm_sync_hint": "後で '{slug} llm sync' を実行して最新データを取得してください",
    "postgen.llm_fixtures_fallback": (
        "静的フィクスチャデータは利用可能ですが、古い可能性があります"
    ),
    "postgen.ready": "プロジェクトの準備完了！",
    "postgen.ready_with_failures": "Project created, but some steps did not finish:",
    "postgen.next_steps": "次のステップ：",
    "postgen.next_cd": "   cd {path}",
    "postgen.next_serve": "   make serve",
    "postgen.next_dashboard": "   Overseer を開く：{url}",
    # ── 生成後：プロジェクトマップ ─────────────────────────────────────
    "projectmap.title": "プロジェクト構成：",
    "projectmap.components": "コンポーネント",
    "projectmap.services": "ビジネスロジック",
    "projectmap.models": "データベースモデル",
    "projectmap.cli": "CLI コマンド",
    "projectmap.entrypoints": "実行ターゲット",
    "projectmap.tests": "テストスイート",
    "projectmap.migrations": "マイグレーション",
    "projectmap.auth": "認証",
    "projectmap.ai": "AI チャット",
    "projectmap.comms": "コミュニケーション",
    "projectmap.insights": "Adoption metrics",
    "projectmap.payment": "Payments and subscriptions",
    "projectmap.documents": "Document store",
    "projectmap.research": "Saved searches",
    "projectmap.tracker": "Tracked work",
    "projectmap.meetings": "Meeting bot",
    "projectmap.blog": "Markdown blog",
    "projectmap.finance": "Personal finance",
    "projectmap.docs": "ドキュメント",
    # ── 生成後：フッター ───────────────────────────────────────────────
    "postgen.docs_link": "ドキュメント：https://docs.aegis-stack.io",
    "postgen.star_prompt": ("Aegis Stack が役に立ったら、ぜひスターをお願いします："),
    # ── add-service コマンド ───────────────────────────────────────────
    "add_service.title": "Aegis Stack — サービス追加",
    "add_service.project": "プロジェクト：{path}",
    "add_service.error_no_args": (
        "エラー：サービス引数が必要です（または --interactive を使用）"
    ),
    "add_service.usage_hint": "使い方：aegis add-service auth,ai",
    "add_service.interactive_hint": "または：aegis add-service --interactive",
    "add_service.interactive_ignores_args": (
        "警告：--interactive フラグはサービス引数を無視します"
    ),
    "add_service.no_selected": "サービスが選択されていません",
    "add_service.already_enabled": "有効化済み：{services}",
    "add_service.experimental_warning": "{service} is experimental: its schema, APIs and CLI surface may change between releases.",
    "add_service.all_enabled": "要求されたサービスはすべて有効化済みです！",
    "add_service.validation_failed": "サービスバリデーション失敗：{error}",
    "add_service.load_config_failed": "プロジェクト設定の読み込み失敗：{error}",
    "add_service.services_to_add": "追加するサービス：",
    "add_service.required_components": "必要なコンポーネント（自動追加）：",
    "add_service.already_have_components": (
        "必要なコンポーネントは設定済み：{components}"
    ),
    "add_service.confirm": "これらのサービスを追加しますか？",
    "add_service.adding_component": "必要なコンポーネントを追加中：{component}...",
    "add_service.failed_component": "コンポーネント {component} の追加失敗：{error}",
    "add_service.added_files": "{count} ファイル追加",
    "add_service.skipped_files": "{count} ファイルスキップ（既存）",
    "add_service.preserved_files": "{count} 件の共有ファイルは手動での確認が必要です（上記のメッセージを参照）",
    "add_service.adding_service": "サービスを追加中：{service}...",
    "add_service.failed_service": "サービス {service} の追加失敗：{error}",
    "add_service.resolve_failed": "サービス依存の解決に失敗：{error}",
    "add_service.bootstrap_alembic": "Alembic 基盤をブートストラップ中...",
    "add_service.created_file": "作成：{file}",
    "add_service.generated_migration": "マイグレーション生成：{name}",
    "add_service.applying_migrations": "データベースマイグレーションを適用中...",
    "add_service.migration_failed": (
        "警告：自動マイグレーション失敗。手動で 'make migrate' を実行してください。"
    ),
    "add_service.success": "サービス追加完了！",
    "add_service.failed": "サービス追加失敗：{error}",
    "add_service.commit_or_stash": (
        "Commit or stash your changes before running 'aegis add-service': "
        "a failed add is undone by resetting to the last commit."
    ),
    "add_service.help_opt_finish": "Finish a previous add that stopped on conflicts: write and apply its migrations",
    "add_service.finish_nothing": "No conflicted add pending - nothing to finish",
    "add_service.rolled_back": "Nothing was added. {detail}",
    "add_service.auth_setup": "Auth サービスのセットアップ：",
    "add_service.auth_create_users": "   1. テストユーザーを作成：{cmd}",
    "add_service.auth_view_routes": "   2. 認証ルートを確認：{url}",
    "add_service.ai_setup": "AI サービスのセットアップ：",
    "add_service.ai_set_provider": (
        "   1. .env に {env_var} を設定（openai, anthropic, google, groq）"
    ),
    "add_service.ai_set_api_key": "   {step}. プロバイダーの API キーを設定（{env_var} など）",
    "add_service.ai_test_cli": "   {step}. CLI でテスト：{cmd}",
    # ── remove-service コマンド ────────────────────────────────────────
    "remove_service.title": "Aegis Stack — サービス削除",
    "remove_service.project": "プロジェクト：{path}",
    "remove_service.error_no_args": (
        "エラー：サービス引数が必要です（または --interactive を使用）"
    ),
    "remove_service.usage_hint": "使い方：aegis remove-service auth,ai",
    "remove_service.interactive_hint": "または：aegis remove-service --interactive",
    "remove_service.interactive_ignores_args": (
        "警告：--interactive フラグはサービス引数を無視します"
    ),
    "remove_service.no_selected": "削除対象のサービスが選択されていません",
    "remove_service.not_enabled": "未有効：{services}",
    "remove_service.nothing_to_remove": "削除対象のサービスがありません！",
    "remove_service.validation_failed": "サービスバリデーション失敗：{error}",
    "remove_service.load_config_failed": ("プロジェクト設定の読み込み失敗：{error}"),
    "remove_service.services_to_remove": "削除するサービス：",
    "remove_service.auth_warning": "重要：Auth サービスに関する警告",
    "remove_service.auth_delete_intro": "Auth サービスを削除すると以下が削除されます：",
    "remove_service.auth_delete_endpoints": "ユーザー認証 API エンドポイント",
    "remove_service.auth_delete_models": "ユーザーモデルと認証サービス",
    "remove_service.auth_delete_jwt": "JWT トークン処理コード",
    "remove_service.auth_db_note": (
        "注意：データベーステーブルと Alembic マイグレーションは削除されません。"
    ),
    "remove_service.warning_delete": (
        "警告：サービスのファイルがプロジェクトから削除されます！"
    ),
    "remove_service.confirm": "これらのサービスを削除しますか？",
    "remove_service.removing": "サービスを削除中：{service}...",
    "remove_service.failed_service": "サービス {service} の削除失敗：{error}",
    "remove_service.removed_files": "{count} ファイル削除",
    "remove_service.success": "サービス削除完了！",
    "remove_service.failed": "サービス削除失敗：{error}",
    # ── version コマンド ──────────────────────────────────────────────
    "version.info": "Aegis Stack CLI v{version}",
    # ── components コマンド ───────────────────────────────────────────
    "components.core_title": "コアコンポーネント",
    "components.backend_desc": (
        "  backend      - FastAPI バックエンドサーバー（常に含まれます）"
    ),
    "components.frontend_desc": (
        "  frontend     - Flet フロントエンドインターフェース（常に含まれます）"
    ),
    "components.infra_title": "インフラコンポーネント",
    "components.frontend_title": "FRONTEND COMPONENTS",
    "components.requires": "必須：{deps}",
    "components.recommends": "推奨：{deps}",
    "components.usage_hint": (
        "'aegis init PROJECT_NAME --components redis,worker' でコンポーネントを選択"
    ),
    # ── services コマンド ──────────────────────────────────────────────
    "services.title": "利用可能なサービス",
    "services.category_app": "アプリサービス",
    "services.category_ai": "AI サービス",
    "services.category_data": "データサービス",
    "services.category_compute": "コンピュートサービス",
    "services.category_platform": "プラットフォームサービス",
    "services.category_stack": "スタックサービス",
    "services.requires_components": "必須コンポーネント：{deps}",
    "services.recommends_components": "推奨コンポーネント：{deps}",
    "services.requires_services": "必須サービス：{deps}",
    "services.none_available": "  利用可能なサービスはまだありません。",
    "services.usage_hint": (
        "'aegis init PROJECT_NAME --services auth' でサービスを追加"
    ),
    # ── update コマンド ───────────────────────────────────────────────
    "update.title": "Aegis Stack — テンプレート更新",
    "update.not_copier": "プロジェクト {path} は Copier で生成されていません。",
    "update.copier_only": (
        "'aegis update' コマンドは Copier 生成プロジェクトでのみ使用できます。"
    ),
    "update.need_regen": "v0.2.0 以前に生成されたプロジェクトは再生成が必要です。",
    "update.project": "プロジェクト：{path}",
    "update.commit_or_stash": (
        "'aegis update' 実行前に変更をコミットまたはスタッシュしてください。"
    ),
    "update.clean_required": (
        "Copier は安全にマージするためクリーンな git ツリーが必要です。"
    ),
    "update.git_clean": "git ツリーはクリーンです",
    "update.dirty_tree": "git ツリーに未コミットの変更があります",
    "update.changelog_breaking": "破壊的変更：",
    "update.changelog_features": "新機能：",
    "update.changelog_fixes": "バグ修正：",
    "update.changelog_other": "その他の変更：",
    "update.current_commit": "   現在：{commit}...",
    "update.target_commit": "   目標：{commit}...",
    "update.unknown_version": "警告：現在のテンプレートバージョンを特定できません",
    "update.untagged_commit": (
        "プロジェクトはタグなしコミットから生成された可能性があります"
    ),
    "update.custom_template": "カスタムテンプレート使用（{source}）：{path}",
    "update.version_info": "バージョン情報：",
    "update.current_cli": "   現在の CLI：      {version}",
    "update.current_template": "   現在のテンプレート：{version}",
    "update.current_template_commit": "   現在のテンプレート：{commit}...（コミット）",
    "update.current_template_unknown": "   現在のテンプレート：不明",
    "update.target_template": "   目標テンプレート：  {version}",
    "update.already_at_version": "プロジェクトは既に指定バージョンです",
    "update.already_at_commit": "プロジェクトは既に目標コミットです",
    "update.ahead_of_target": (
        "プロジェクトはターゲットのテンプレートバージョンより新しいです"
    ),
    "update.ahead_of_target_hint": (
        "更新はありません。特定のバージョンを指定するには --to-version を使用してください。"
    ),
    "update.downgrade_blocked": "ダウングレード非対応",
    "update.downgrade_reason": (
        "Copier は古いテンプレートバージョンへのダウングレードに対応していません。"
    ),
    "update.changelog": "変更履歴：",
    "update.dry_run": "ドライランモード — 変更は適用されません",
    "update.preview_header": "What this would do to your files:",
    "update.preview_synced": "   {count} file(s) would be updated",
    "update.preview_conflicts": "   {count} file(s) would need manual resolution:",
    "update.preview_removed": "   {count} file(s) the template no longer ships would be removed",
    "update.preview_more": "      ... and {count} more",
    "update.preview_nothing": "   No file changes - the template output matches this project",
    "update.preview_unavailable": "Could not preview file changes: {error}",
    "update.dry_run_hint": "更新を適用するには次を実行：",
    "update.confirm": "この更新を適用しますか？",
    "update.cancelled": "更新をキャンセルしました",
    "update.creating_backup": "バックアップポイントを作成中...",
    "update.backup_created": "   バックアップ作成：{tag}",
    "update.backup_failed": "バックアップポイントを作成できませんでした",
    "update.requirement_enabled": "{part} requires {required}: turning {required} on",
    "update.updating": "プロジェクトを更新中...",
    "update.updating_to": "テンプレートバージョン {version} に更新中",
    "update.moved_files": "   ネストされたディレクトリから {count} ファイルを移動",
    "update.synced_files": "   {count} テンプレート変更を同期",
    "update.merge_conflicts": (
        "   {count} file(s) need manual resolution (each one is named below):"
    ),
    "update.removed_files": "   Removed {count} file(s) the template no longer ships",
    "update.stale_files": (
        "   {count} customized file(s) are no longer part of the template.\n"
        "   They were kept, but nothing loads them any more - review and delete:"
    ),
    "update.shadowed_files": (
        "   {count} template module(s) were NOT written - this project has a\n"
        "   package of the same name beside them, and Python imports that:"
    ),
    "update.answers_backfilled": (
        "   {count} question(s) this version added were answered with the\n"
        "   template default. Edit .copier-answers.yml and update again to change:"
    ),
    "update.finish_pending": (
        "   An update to {ref} is pending, stopped on conflicts.\n"
        "   Nothing was changed. Resolve any file below, then run: aegis update --finish"
    ),
    "update.finish_target_conflict": (
        "An update to {pending} is already pending; you asked for {requested}.\n"
        "   Finish it (aegis update --finish), or abandon it by deleting\n"
        "   .git/aegis-update-pending.json, then re-run for {requested}."
    ),
    "update.finish_template_conflict": (
        "The pending update reads its template from {pending}; you asked for\n"
        "   {requested}. Finish it (aegis update --finish), or abandon it by\n"
        "   deleting .git/aegis-update-pending.json, then re-run."
    ),
    "update.running_postgen": "生成後タスクを実行中...",
    "update.skipping_postgen_conflicts": (
        "Skipping post-generation tasks — merge conflicts present.\n"
        "   Resolve <<<<<<< markers, then run: uv sync && make check"
    ),
    "update.version_updated": "   __aegis_version__ を {version} に更新",
    "update.success": "更新完了！",
    "update.partial_success": ("更新完了（一部の生成後タスクが失敗）"),
    "update.partial_detail": "   一部のセットアップタスクが失敗しました。上記の詳細を確認してください。",
    "update.local_template_pinned": "This project's _src_path now points at {path}, which exists only on this machine. Set it back to {url} before committing, or updates fail everywhere else.",
    "update.next_steps": "次のステップ：",
    "update.next_review": "   1. 変更を確認：git diff",
    "update.next_conflicts": "   2. コンフリクトを確認（*.rej ファイル）",
    "update.next_test": "   3. テストを実行：make check",
    "update.next_commit": "   4. 変更をコミット：git add . && git commit",
    "update.notice_header": "デプロイ前にご確認ください：",
    "update.notice_env_renamed": "   .env に {name} が設定されていますが、Settings では宣言されていません（起動に失敗します）：{replacement}",
    "update.notice_env_removed": "   .env に {name} が設定されていますが、Settings では宣言されていません（起動に失敗します）：削除してください",
    "update.notice_env_stale_default": "   .env keeps the old default for {name}: {replacement}",
    "update.notice_behavior": "   {since} 以降：{message}",
    "update.notice_restore": "      以前の動作を維持するには：{restore}",
    "update.help_opt_finish": "競合で中断した前回の更新を完了する：生成後タスクを実行し、テンプレートバージョンを進めます",
    "update.finish_resuming": "競合で中断した {ref} への更新を再開しています...",
    "update.finish_nothing": "保留中の競合更新はありません - 完了するものがありません (nothing to finish)",
    "update.finish_blocked": "{count} 個のファイルにまだ競合があります。解決してから実行してください：{cmd}",
    "update.target_unresolved": "{ref} をコミットに解決できないため、更新後のプロジェクトの基準を記録できません。タグ、ブランチ、または完全な SHA を指定してください。",
    "update.finish_done": "更新が完了しました！",
    "update.next_finish": "   5. 競合を解決した後：aegis update --finish",
    "update.failed": "更新失敗：{error}",
    "update.rollback_prompt": "以前の状態にロールバックしますか？",
    "update.manual_rollback": "手動ロールバック：git reset --hard {tag}",
    "update.troubleshooting": "トラブルシューティング：",
    "update.troubleshoot_clean": "   - git ツリーがクリーンか確認してください",
    "update.troubleshoot_version": "   - バージョン/コミットが存在するか確認してください",
    "update.troubleshoot_docs": "   - 更新の問題については Copier ドキュメントを参照してください",
    # ── ingress コマンド ───────────────────────────────────────────────
    "ingress.title": "Aegis Stack — Ingress TLS 有効化",
    "ingress.project": "プロジェクト：{path}",
    "ingress.not_found": "Ingress コンポーネントが見つかりません。先に追加します...",
    "ingress.add_confirm": "Ingress コンポーネントを追加しますか？",
    "ingress.add_failed": "Ingress コンポーネントの追加失敗：{error}",
    "ingress.added": "Ingress コンポーネント追加完了。",
    "ingress.tls_already": "このプロジェクトでは TLS は既に有効です。",
    "ingress.domain_label": "   ドメイン：{domain}",
    "ingress.acme_email": "   ACME メール：{email}",
    "ingress.domain_prompt": (
        "ドメイン名（例：example.com、IP ベースルーティングの場合は空欄）"
    ),
    "ingress.email_reuse": "既存のメールを ACME に使用：{email}",
    "ingress.email_prompt": "Let's Encrypt 通知用メールアドレス",
    "ingress.email_required": (
        "エラー：TLS には --email が必要です（Let's Encrypt に必要）"
    ),
    "ingress.tls_config": "TLS 設定：",
    "ingress.domain_none": "   ドメイン：（なし — IP/PathPrefix ルーティング）",
    "ingress.tls_confirm": "この設定で TLS を有効にしますか？",
    "ingress.enabling": "TLS を有効化中...",
    "ingress.updated_file": "   更新：{file}",
    "ingress.created_file": "   作成：{file}",
    "ingress.success": "TLS 有効化完了！",
    "ingress.available_at": "   アプリの URL：https://{domain}",
    "ingress.https_configured": "   Let's Encrypt で HTTPS が設定しました",
    "ingress.next_steps": "次のステップ：",
    "ingress.next_deploy": "   1. デプロイ：aegis deploy",
    "ingress.next_ports": "   2. サーバーのポート 80 と 443 を開放してください",
    "ingress.next_dns": (
        "   3. {domain} の DNS A レコードをサーバー IP に向けてください"
    ),
    "ingress.next_certs": "   証明書は初回リクエスト時に自動プロビジョニングされます",
    # ── deploy コマンド ────────────────────────────────────────────────
    "deploy.no_config": (
        "デプロイ設定が見つかりません。先に 'aegis deploy-init' を実行してください。"
    ),
    "deploy.init_saved": "デプロイ設定を保存：{file}",
    "deploy.init_host": "   ホスト：{host}",
    "deploy.init_user": "   ユーザー：{user}",
    "deploy.init_path": "   パス：{path}",
    "deploy.init_docker_context": "   Docker コンテキスト：{context}",
    "deploy.prompt_host": "サーバーの IP またはホスト名",
    "deploy.init_gitignore": (
        "注意：デプロイ設定のコミットを避けるため .aegis/ を .gitignore に追加検討してください"
    ),
    "deploy.setup_title": "サーバー {target} をセットアップ中...",
    "deploy.checking_ssh": "SSH 接続を確認中...",
    "deploy.adding_host_key": "サーバーを known_hosts に追加中...",
    "deploy.ssh_keyscan_failed": "SSH ホストキーの取得失敗：{error}",
    "deploy.ssh_failed": "SSH 接続失敗：{error}",
    "deploy.copying_script": "セットアップスクリプトをサーバーにコピー中...",
    "deploy.copy_failed": "セットアップスクリプトのコピー失敗",
    "deploy.running_setup": "サーバーセットアップを実行中（数分かかる場合があります）...",
    "deploy.setup_failed": "サーバーセットアップ失敗",
    "deploy.setup_script_missing": "サーバーセットアップスクリプトが見つかりません：{path}",
    "deploy.setup_script_hint": (
        "プロジェクトが Ingress コンポーネント付きで作成されたか確認してください。"
    ),
    "deploy.setup_complete": "サーバーセットアップ完了！",
    "deploy.setup_verify": "インストール確認：",
    "deploy.setup_verify_docker": "  Docker：{version}",
    "deploy.setup_verify_compose": "  Docker Compose：{version}",
    "deploy.setup_verify_uv": "  uv：{version}",
    "deploy.setup_verify_app_dir": "  アプリディレクトリ：{path}",
    "deploy.setup_next": "次に 'aegis deploy' でアプリケーションをデプロイしてください",
    # ── deploy-setup --public-key ──
    "deploy.pubkey_missing": "Public key file not found: {path}",
    "deploy.installing_pubkey": (
        "Installing public key into {user}'s authorized_keys..."
    ),
    "deploy.pubkey_install_failed": "Failed to install public key: {error}",
    "deploy.pubkey_installed": "  Public key installed",
    # ── deploy-cd-setup ──
    "deploy.cd_gh_not_installed": (
        "GitHub CLI (gh) is not installed. Install it from https://cli.github.com/"
    ),
    "deploy.cd_gh_not_authed": (
        "GitHub CLI is not authenticated. Run 'gh auth login' first."
    ),
    "deploy.cd_repo_not_detected": (
        "Could not detect GitHub repo from 'git remote get-url origin'. "
        "Pass --repo OWNER/NAME explicitly."
    ),
    "deploy.cd_already_configured": (
        "CD is already configured for this project (key fingerprint: "
        "{fingerprint}). Use --force to rotate."
    ),
    "deploy.cd_secret_exists": (
        "GitHub Actions secrets already exist: {names}. Use --force to overwrite."
    ),
    "deploy.cd_workflow_exists": (
        "Workflow already exists at {path}. Use --force to overwrite."
    ),
    "deploy.cd_title": ("Setting up GitHub Actions CD for {repo} → {target}..."),
    "deploy.cd_plan_header": "Plan:",
    "deploy.cd_plan_keygen": (
        "  1. Generate dedicated ed25519 deploy key (no passphrase)"
    ),
    "deploy.cd_plan_install": (
        "  2. Install public key in {user}@{host}:~/.ssh/authorized_keys"
    ),
    "deploy.cd_plan_secrets": (
        "  3. Push DEPLOY_SSH_KEY / DEPLOY_HOST / DEPLOY_USER / DEPLOY_CONFIG to {repo} secrets"
    ),
    "deploy.cd_plan_workflow": "  4. Scaffold {path}",
    "deploy.cd_dry_run": "Dry run; no changes made.",
    "deploy.cd_generating_key": "Generating ed25519 deploy key...",
    "deploy.cd_keygen_failed": "ssh-keygen failed: {error}",
    "deploy.cd_installing_pubkey": ("Installing public key on {user}@{host}..."),
    "deploy.cd_install_failed": "Failed to install public key: {error}",
    "deploy.cd_pushing_secrets": "Pushing secrets to {repo}...",
    "deploy.cd_secret_failed": "Failed to set secret {name}: {error}",
    "deploy.cd_writing_workflow": "Writing {path}...",
    "deploy.cd_kept_key": "  Private key copy saved to {path}",
    "deploy.cd_complete": "GitHub Actions CD configured!",
    "deploy.cd_fingerprint": "  Deploy key fingerprint: {fingerprint}",
    "deploy.cd_next_commit": "  Next: commit {path} and push.",
    "deploy.cd_next_env": "  To ship the env from Actions too: aegis deploy-cd-env",
    "deploy.cd_next_run": ("  Then trigger a deploy from the Actions tab on GitHub."),
    "deploy.cd_key_discarded": (
        "Note: the private key was sent to GitHub secrets and discarded "
        "locally. GitHub secrets are write-only — you can't retrieve it later."
    ),
    "deploy.cd_key_recover_hint": (
        "  To keep a local copy on future setup, pass --keep-key PATH. "
        "To rotate and save a copy now, run: aegis deploy-cd-setup --force "
        "--keep-key PATH"
    ),
    "deploy.deploying": "{host} にデプロイ中...",
    "deploy.creating_backup": "バックアップ {timestamp} を作成中...",
    "deploy.backup_failed": "バックアップ作成失敗：{error}",
    "deploy.backup_db": "PostgreSQL データベースをバックアップ中...",
    "deploy.backup_db_neon": "データベースは Neon が管理しています（ブランチ / ポイントインタイムリストア）。ローカルバックアップをスキップします",
    "deploy.backup_db_failed": (
        "警告：データベースバックアップ失敗、バックアップなしで続行"
    ),
    "deploy.backup_created": "バックアップ作成：{timestamp}",
    "deploy.backup_pruned": "古いバックアップを削除：{name}",
    "deploy.backup_sqlite": "Snapshotting SQLite database...",
    "deploy.backup_sqlite_failed": (
        "Warning: SQLite snapshot failed; this backup may not hold the database"
    ),
    "deploy.backup_storage_failed": "Warning: Object storage backup failed",
    "deploy.env_unsafe": "{file} のままではアプリが無防備な状態で公開されます。{settings} を修正してください（AUTH_ENABLED=true、APP_ENV=prod、openssl rand -hex 32 で新しい SECRET_KEY）。その後もう一度デプロイしてください。各設定は .env.deploy.example に説明があります。",
    "deploy.disk_low": "{host} の空き容量が {free}GB しかありません（{need}GB 必要）。回収方法：docker image prune -af && docker builder prune -af",
    "deploy.pruning": "Docker のディスク領域を回収中（未使用イメージと古いビルドキャッシュ）...",
    "deploy.prune_failed": "Docker のディスク領域を回収できませんでした。デプロイ自体は成功しています。",
    "deploy.no_existing": "既存のデプロイが見つかりません、バックアップをスキップ",
    "deploy.syncing": "ファイルをサーバーに同期中...",
    "deploy.mkdir_failed": "リモートディレクトリ '{path}' の作成失敗",
    "deploy.sync_failed": "ファイル同期失敗",
    "deploy.sync_deleted": "Removed {count} path(s) from the server that the project does not ship (keep server-only ones with server.keep in .aegis/deploy.yml):",
    "deploy.copying_env": "{file} を .env としてサーバーにコピー中...",
    "deploy.env_copy_failed": ".env ファイルのコピー失敗",
    "deploy.stopping": "既存サービスを停止中...",
    "deploy.building": "サーバーでサービスをビルド＆起動中...",
    "deploy.start_failed": "サービスの起動失敗",
    "deploy.auto_rollback": "前のバージョンに自動ロールバック中...",
    "deploy.health_waiting": "コンテナの安定化を待機中...",
    "deploy.health_attempt": "ヘルスチェック {n}/{total} 回目...",
    "deploy.health_passed": "ヘルスチェック合格",
    "deploy.health_retry": "ヘルスチェック失敗、{interval} 秒後に再試行...",
    "deploy.health_all_failed": "すべてのヘルスチェックが失敗",
    "deploy.rolled_back": "バックアップ {timestamp} にロールバック完了",
    "deploy.rollback_failed": "ロールバック失敗！手動対応が必要です。",
    "deploy.health_failed_hint": (
        "デプロイ完了但しヘルスチェック失敗。ログを確認：aegis deploy-logs"
    ),
    "deploy.complete": "デプロイ完了！",
    "deploy.rolling_starting": "{host} へローリングデプロイ中...",
    "deploy.rolling_building": "Webサーバーイメージをビルド中...",
    "deploy.rolling_migrating": (
        "Bringing the database up to the new code before anything restarts..."
    ),
    "deploy.rolling_migrate_failed": (
        "The database could not be brought up to the new code; nothing was "
        "restarted and the old code is still serving. See the output above."
    ),
    "deploy.rolling_pausing": "ワーカーキューを一時停止中...",
    "deploy.rolling_pause_failed": (
        "一時停止フラグの設定に失敗。ワーカーがジョブの途中で "
        "SIGTERM される可能性があります。"
    ),
    "deploy.rolling_draining": ("ワーカーのドレインを最大 {seconds} 秒待機中..."),
    "deploy.rolling_drain_timeout": (
        "ワーカーが時間内にドレインされませんでした。一時停止フラグ "
        "を解除し、中断します。"
    ),
    "deploy.rolling_recreating": "再作成中：{services}",
    "deploy.rolling_webserver": (
        "Webサーバーをローリング再起動中（正常化まで最大{seconds}秒待機）..."
    ),
    "deploy.rolling_rollout_failed": (
        "docker rollout に失敗しました。デプロイ先ホストの "
        "~/.docker/cli-plugins/ にプラグインがインストールされて "
        "いますか？"
    ),
    "deploy.rolling_complete": "ローリングデプロイ完了！",
    "deploy.app_running": "   アプリケーション：{url}",
    "deploy.overseer": "   Overseer ダッシュボード：{url}",
    "deploy.overseer_allowlist": "   （Traefik はプライベートネットワークからのみ許可します。.env の ADMIN_IP_ALLOWLIST に自分の IP を追加して再デプロイしてください）",
    "deploy.record_failed": "   サーバーに記録できませんでした（履歴）：{error}",
    "deploy.view_logs": "   ログ確認：aegis deploy-logs",
    "deploy.check_status": "   ステータス確認：aegis deploy-status",
    "deploy.backup_complete": "バックアップ完了！",
    "deploy.creating_backup_on": "{host} でバックアップを作成中...",
    "deploy.no_backups": "バックアップが見つかりません。",
    "deploy.backups_header": "{host} のバックアップ（合計 {count} 件）：",
    "deploy.col_timestamp": "タイムスタンプ",
    "deploy.col_size": "サイズ",
    "deploy.col_database": "データベース",
    "deploy.rollback_hint": (
        "ロールバック：aegis deploy-rollback --backup <timestamp>"
    ),
    "deploy.no_backups_available": "利用可能なバックアップがありません。",
    "deploy.rolling_back": "{host} でバックアップ {backup} にロールバック中...",
    "deploy.server_unread": "Could not read the server: {error}",
    "deploy.rollback_not_found": "バックアップが見つかりません：{timestamp}",
    "deploy.rollback_stopping": "サービスを停止中...",
    "deploy.rollback_restoring": "バックアップ {timestamp} からファイルを復元中...",
    "deploy.rollback_restore_failed": "ファイル復元失敗：{error}",
    "deploy.rollback_data_failed": "Failed to restore data: {error}",
    "deploy.rollback_db": "データベースを復元中...",
    "deploy.rollback_db_neon": "データベースの復旧は Neon が管理しています（ブランチ / ポイントインタイムリストア）。ローカル復元をスキップします",
    "deploy.rollback_pg_wait": "PostgreSQL の準備完了を待機中...",
    "deploy.rollback_pg_timeout": (
        "PostgreSQL の準備が完了しませんでした、復元を試行します"
    ),
    "deploy.rollback_no_dump": "Backup {timestamp} holds no database dump: the database stays as it is",
    "deploy.rollback_dump_partial": "The database dump in backup {timestamp} is incomplete, so nothing was rolled back. Pick another one: aegis deploy-backups",
    "deploy.rollback_dump_failed": "Could not restore the database, which is as it was before the rollback: {error}",
    "deploy.rollback_starting": "サービスを起動中...",
    "deploy.rollback_start_failed": "ロールバック後のサービス起動失敗",
    "deploy.rollback_complete": "ロールバック完了！",
    "deploy.rollback_failed_final": "ロールバック失敗！",
    "deploy.status_header": "{host} のサービスステータス：",
    "deploy.stop_stopping": "サービスを停止中...",
    "deploy.stop_success": "サービス停止完了",
    "deploy.stop_failed": "サービス停止失敗",
    "deploy.restart_restarting": "サービスを再起動中...",
    "deploy.restart_success": "サービス再起動完了",
    "deploy.restart_failed": "サービス再起動失敗",
    # ── Shared CLI help text ───────────────────────────────────────────
    "common.help_project_path_full": "Aegis Stack プロジェクトのパス（デフォルト：現在のディレクトリ）",
    "common.help_project_path": "プロジェクトのパス（デフォルト：現在のディレクトリ）",
    "common.help_yes": "確認をスキップ",
    "common.help_yes_plural": "すべての確認をスキップ",
    "common.help_interactive_components": "コンポーネントを対話形式で選択",
    "common.help_interactive_services": "サービスを対話形式で選択",
    "common.help_force": "バージョン不一致の警告を無視して強制実行",
    "common.experimental": "experimental",
    # ── init CLI help ──────────────────────────────────────────────────
    "blueprints.title": "AVAILABLE BLUEPRINTS",
    "blueprints.none_available": "No blueprints available.",
    "blueprints.includes": "Includes: {names}",
    "blueprints.usage_hint": "Start a project from one:",
    "init.help_opt_from": (
        "Initialize from an existing .copier-answers.yml file or project directory"
    ),
    "init.from_answers_conflict": (
        "Cannot combine --from with --components, --services, or --blueprint"
    ),
    "init.from_answers_inside_target": (
        "Choose a different destination. Overwriting this folder would delete the source answers."
    ),
    "init.from_answers_missing": "Answers file not found: {path}",
    "init.from_answers_invalid": "Could not read answers file '{path}': {error}",
    "init.from_answers_source": "Answers File:",
    "init.from_answers_plugins": (
        "The source answers file listed plugins that are not installed automatically. "
        "Add them afterwards with:"
    ),
    "init.help_opt_blueprint": (
        "Start from a named blueprint (a preset component/service selection)"
    ),
    "init.unknown_blueprint": "Unknown blueprint: {name}. Available: {available}",
    "init.help_arg_name": "作成する新しい Aegis Stack プロジェクト名",
    "init.help_opt_components": "コンポーネントのリスト、カンマ区切り（redis、worker、scheduler、database）",
    "init.help_opt_python": "生成プロジェクトの Python バージョン（3.11、3.12、3.13、または 3.14）",
    "init.help_opt_force": "既存ディレクトリがある場合は上書き",
    "init.help_opt_directory": "プロジェクトを作成するディレクトリ（デフォルト：現在のディレクトリ）",
    "init.help_opt_template_version": "指定したテンプレートバージョンから生成（タグ、コミット、ブランチ）",
    "init.help_opt_no_llm_sync": "プロジェクト生成後の LLM カタログ同期をスキップ（AI サービスのみ）",
    "init.help_opt_dev": "開発モード：ワーキングツリーからテンプレートを読み込む（未コミットの変更を含む）",
    "init.help_opt_services": "サービス：{services}。AI オプション：ai[framework,backend,providers]、framework={frameworks}、backend={backends}、providers={providers}",
    # ── add CLI help ───────────────────────────────────────────────────
    "add.help_arg_components": "追加するコンポーネントのリスト、カンマ区切り（scheduler、worker、database）",
    "add.help_opt_scheduler_backend": "スケジューラのバックエンド：「memory」（デフォルト）または「sqlite」（永続化を有効化）",
    # ── update CLI help ────────────────────────────────────────────────
    "update.help_opt_to_version": "指定バージョンへ更新（デフォルト：最新）",
    "update.help_opt_dry_run": "変更を適用せずプレビューのみ",
    "update.help_opt_template_path": "インストール済みバージョンの代わりに任意のテンプレートパスを使用",
    # ── remove CLI help ────────────────────────────────────────────────
    "remove.help_arg_components": "削除するコンポーネントのリスト、カンマ区切り（scheduler、worker、database）",
    # ── add-service CLI help ───────────────────────────────────────────
    "add_service.help_arg_services": "追加するサービスのリスト、カンマ区切り（auth、ai）",
    # ── remove-service CLI help ────────────────────────────────────────
    "remove_service.help_arg_services": "削除するサービスのリスト、カンマ区切り（auth、ai、comms）",
    # ── ingress CLI help ───────────────────────────────────────────────
    "ingress.help_opt_domain": "TLS 証明書用のドメイン名（例：example.com）",
    "ingress.help_opt_email": "Let's Encrypt 証明書通知の送信先メールアドレス",
    # ── deploy CLI help ────────────────────────────────────────────────
    "deploy.help_opt_host": "サーバーの IP アドレスまたはホスト名",
    "deploy.help_opt_user": "デプロイに使用する SSH ユーザー",
    "deploy.help_opt_path": "サーバー上のデプロイパス",
    "deploy.help_opt_public_key": "デプロイユーザーの authorized_keys に追加する公開鍵のパス（冪等）。これによりデプロイ前に手動で ssh-copy-id を実行する必要がなくなります。",
    "deploy.help_opt_build": "デプロイ前にイメージをビルド",
    "deploy.help_opt_backup": "デプロイ前にバックアップを作成",
    "deploy.help_opt_health": "デプロイ完了後にヘルスチェックを実行",
    "deploy.help_opt_rolling": (
        "Deploy without downtime: back up, bring the database up to the new "
        "code, pause the worker queue so in-flight jobs finish, then swap the "
        "webserver for a healthy new replica. Additive migrations only."
    ),
    "deploy.help_opt_drain_timeout": (
        "ローリングデプロイでキューを一時停止した後、ワーカーが "
        "ドレインされるまで待機する秒数（既定：90）。"
    ),
    "deploy.help_opt_rollout_timeout": (
        "ローリングデプロイで docker-rollout が新しいWebサーバーの "
        "正常化を待つ秒数。60秒の固定値ではなく、コンテナの HEALTHCHECK "
        "予算（start_period + retries × interval）に合わせて設定します"
        "（既定：900）。"
    ),
    "deploy.help_opt_rollback_backup": "ロールバック先のバックアップタイムスタンプ（デフォルト：最新）",
    "deploy.help_opt_logs_follow": "ログ出力を継続して表示",
    "deploy.help_opt_logs_service": "指定したサービスのログのみ表示",
    "deploy.help_opt_shell_service": "接続先のサービス",
    "deploy.help_arg_exec_command": "コンテナ内で実行するコマンド（-- の後に記述）。",
    "deploy.upload_not_sqlite": "アップロードできるのは SQLite データベースのみです。このプロジェクトは SQLite ではありません。",
    "deploy.upload_snapshot": "このマシンのデータベースのスナップショットを作成中...",
    "deploy.upload_no_snapshot": "このマシンのデータベースを読めませんでした。スタックを起動して (make serve) 再試行してください。サーバーには触れていません。",
    "deploy.upload_backup_failed": "サーバーをバックアップできなかったため、データベースは置き換えていません。",
    "deploy.upload_restoring": "サーバーのデータベースを置き換え中...",
    "deploy.upload_refused": "アップロードは拒否され、サーバーは自身のデータベースを保持しています: {error}",
    "deploy.upload_start_failed": "データベースは配置されましたが、スタックが起動しませんでした。理由は aegis deploy-logs で確認できます。",
    "deploy.upload_done": "このマシンのデータベースは {host} にあります。",
    "deploy.upload_confirm": "{host} のデータベースをこのマシンのものに置き換えますか？サーバーのデータベースは先にバックアップされます。",
    "deploy.drill_no_image": "このプロジェクトの Web サーバーイメージが見つかりません: スタックを起動して（make serve）再試行してください。",
    "deploy.drill_restoring": "このマシンに最新のオフサイトコピーを復元中...",
    "deploy.drill_checking": "アプリ自身のコードで復元したコピーを確認中...",
    "deploy.drill_passed": "最新のオフサイトコピーは復元でき、すべての確認に合格しました。",
    "deploy.drill_no_copy": "オフサイトのリポジトリにはまだコピーがありません。最初のコピーは 02:30 に送られます。",
    "deploy.drill_not_sqlite": "復元の予行演習は SQLite のプロジェクトでのみ行えます。このプロジェクトのデータベースは SQLite ではありません。",
    "deploy.drill_not_emptied": "復元したコピーを含む {path} を空にできませんでした。手動で削除してください: {error}",
    "deploy.upload_sent": "{total:.1f} MB 中 {sent:.1f} MB を送信しました...",
    "deploy.storage_check_failed": "The server did not answer `storage check`: {error}",
    "deploy.storage_cannot_check": "サーバーは不足している保存ファイルを一覧できません（プロジェクトが `storage check` より前のものです）。プロジェクトを更新してデプロイし、aegis deploy-upload-storage を実行してください。",
    "deploy.storage_copying": "サーバーのデータベースが参照していてサーバーにない保存ファイル {count} 件をコピー中...",
    "deploy.storage_no_pack": "このマシンの保存ファイルを読めませんでした: スタックを起動して（make serve）再試行してください。サーバーには触れていません。",
    "deploy.storage_refused": "サーバーがファイルを拒否しました: {error}",
    "deploy.storage_still_missing": "サーバーのデータベースが参照する保存ファイル {count} 件がまだ見つかりません。このマシンにもありません:\n{keys}",
    "deploy.storage_done": "サーバーのデータベースが参照する保存ファイルはすべて {host} にあります。",
    "provision.help_opt_data": "local: 最初のデプロイ後、このマシンのデータベースをサーバーにコピーします (SQLite)",
    "provision.help_opt_resume": "途中で止まった作成のみ再開し、新しいサーバーは作成しません",
    "deploy.exec_no_command": "コマンドが指定されていません。-- の後に記述してください。例: aegis deploy-exec -- alembic current",
    "deploy.help_opt_gh_repo": "GitHub リポジトリ（owner/name 形式。デフォルト：git remote origin から自動検出）",
    "deploy.help_opt_gh_merge": "main へのマージごとに、CI 成功後にデプロイ",
    "deploy.help_opt_gh_tags": "v* タグへの push 時もデプロイワークフローを起動",
    "deploy.help_opt_gh_overwrite": "既存の GitHub Secrets と deploy.yml ワークフローを上書き",
    "deploy.help_opt_dry_run": "実際には変更せず、予定されている操作のみ表示",
    "deploy.help_opt_cd_env_file": "送信する env ファイル（デフォルト：.env.deploy）",
    "deploy.cd_env_not_set_up": "このプロジェクトでは CD が設定されていません。先に 'aegis deploy-cd-setup' を実行してください。",
    "deploy.cd_env_missing": "{path} が見つかりません。本番用の env をそこに置くか、--env-file PATH を指定してください。",
    "deploy.cd_env_pushed": "{file} を {name} として {repo} に送信しました。次の Actions からのデプロイで反映されます。",
    "deploy.help_opt_local_key_path": "クリーンアップ前に生成した秘密鍵をコピーする保存先パス。デフォルト：ローカルコピーなし（鍵は GitHub Secrets にのみ保持）。",
    # ── plugins CLI (typer.Typer + commands) ───────────────────────────
    "plugins.help": "インストール済み Aegis プラグインの確認とレジストリの検索",
    "plugins.cannot_read_answers": "{path} を読み込めませんでした：{error}。互換性チェックはスキップされます。",
    "plugins.help_list": "インストール済みプラグインと、このプロジェクトとの互換性を一覧表示します。",
    "plugins.help_opt_list_project_path": "互換性チェック対象のプロジェクト（現在のディレクトリが Aegis プロジェクトの場合はそれを既定）。",
    "plugins.help_opt_list_verbose": "「説明」列を表示する。",
    "plugins.section_in_tree": "組み込み（公式）",
    "plugins.section_external": "外部プラグイン",
    "plugins.col_name": "名前",
    "plugins.col_version": "バージョン",
    "plugins.col_kind": "種類",
    "plugins.col_description": "説明",
    "plugins.col_status": "ステータス",
    "plugins.no_external_installed": "外部プラグインはインストールされていません。pip install aegis-stack-<name> でインストールできます。",
    "plugins.help_info": "単一プラグインの詳細情報を表示します。",
    "plugins.help_arg_info_name": "プラグイン名（例：「auth」、「scraper」）",
    "plugins.help_opt_info_project_path": "互換性チェック対象のプロジェクト。",
    "plugins.not_installed_named": "「{name}」という名前のプラグインはインストールされていません。",
    "plugins.available_list": "利用可能なプラグイン：{names}",
    "plugins.label_first_party": "（公式）",
    "plugins.label_verified": "（検証済み）",
    "plugins.label_unverified": "（コミュニティ、未検証）",
    "plugins.label_kind": "種類：",
    "plugins.label_type": "サブタイプ：",
    "plugins.label_requires_components": "必要なコンポーネント：",
    "plugins.label_recommends_components": "推奨：",
    "plugins.label_requires_services": "必要なサービス：",
    "plugins.label_requires_plugins": "必要なプラグイン：",
    "plugins.label_conflicts": "競合：",
    "plugins.label_python_deps": "Python 依存：",
    "plugins.label_worker_queues": "Worker queues:",
    "plugins.label_agent_tools": "Agent tools:",
    "plugins.label_docker_packages": "System packages:",
    "plugins.label_docker_steps": "Build steps:",
    "plugins.deps_more": "（他 {count} 件）",
    "plugins.section_options": "オプション",
    "plugins.option_choices": "選択肢：",
    "plugins.option_default": "デフォルト：",
    "plugins.option_auto_requires": "（auto_requires あり）",
    "plugins.info_files": "ファイル数：{files}   マイグレーション：{migrations}",
    "plugins.info_cli": "プロジェクトCLI：{project}   aegis CLI：{aegis}",
    "plugins.cli_none": "なし",
    "plugins.section_compat": "互換性",
    "plugins.help_update": "インストール済みプラグインのテンプレートを、現在 pip でインストールされているバージョンで再生成します。",
    "plugins.help_arg_update_name": "更新対象のプラグイン。--all を指定しない場合は必須。",
    "plugins.help_opt_update_all": "プロジェクトの _plugins に登録されているすべてのプラグインを更新。",
    "plugins.help_opt_update_force": "新バージョンの aegis_version 制約が実行中の CLI と非互換でも、更新を適用する。",
    "plugins.update_need_target": "プラグイン名を指定するか、--all を使用してください。",
    "plugins.update_either_not_both": "プラグイン名と --all のどちらか一方のみを指定してください（両方は不可）。",
    "plugins.update_no_plugins_installed": "このプロジェクトにはプラグインがインストールされていません。",
    "plugins.update_not_in_project": "プラグイン「{name}」はこのプロジェクトにインストールされていません。",
    "plugins.update_use_list_hint": "`aegis plugins list` で利用可能なプラグインを確認し、`aegis add <name>` でインストールしてください。",
    "plugins.update_not_pip_installed": "プラグイン「{name}」はプロジェクトの _plugins リストに含まれていますが、pip でインストールされていません。先に `pip install {dist}` を実行してください。",
    "plugins.update_already_at": "{name}（すでに {version}）",
    "plugins.local_changes_replaced": (
        "Replaced {count} locally-modified file(s) owned by '{name}'. "
        "Plugin files are re-rendered on install; your previous versions "
        "were saved to {path}"
    ),
    "plugins.update_forcing": "バージョン不一致を無視して強制更新：{error}",
    "plugins.update_progress": "プラグインを更新中：{name}（{old} → {new}）",
    "plugins.update_confirm_apply": "「{name}」に更新を適用しますか？",
    "plugins.update_skipped_by_user": "{name}（ユーザーによりスキップ）",
    "plugins.update_legacy_strings": "文字列形式の旧 _plugins エントリをスキップ：{entries}。`aegis add <name>` で追加し直して現在の dict 形式へ移行してください。",
    "plugins.update_summary_updated": "更新済み：{count}",
    "plugins.update_summary_skipped": "スキップ：{count}",
    "plugins.update_summary_failed": "失敗：{count}",
    "plugins.help_create": "新しい aegis-stack-<name> Python パッケージのひな型を作成します。",
    "plugins.help_arg_create_name": "プラグイン名（小文字、ハイフンなし）。Python パッケージ名 aegis_stack_<name> およびインストール名 aegis-stack-<name> として使用されます。",
    "plugins.help_opt_create_target": "ひな型を作成する親ディレクトリ。",
    "plugins.help_opt_create_author": "pyproject.toml と README に記載する作者情報。",
    "plugins.help_opt_create_repository": "The plugin's own repo URL, for pyproject.toml.",
    "plugins.help_opt_create_description": "プラグインの 1 行説明。",
    "plugins.create_target_missing": "対象ディレクトリが存在しません：{target}",
    "plugins.create_already_exists": "ディレクトリは既に存在します：{output}",
    "plugins.create_pick_different": "別の名前を指定するか、既存のディレクトリを削除してください。",
    "plugins.create_starting": "プラグインを作成中：{name}",
    "plugins.create_label_target": "出力先：",
    "plugins.create_label_author": "作者：",
    "plugins.create_label_description": "説明：",
    "plugins.create_default_marker": "（デフォルト）",
    "plugins.create_confirm": "ひな型を作成しますか？",
    "plugins.create_cancelled": "キャンセルしました。",
    "plugins.create_success": "{output} に {count} 個のファイルを作成しました",
    "plugins.create_next_steps_header": "次のステップ：",
    "plugins.create_next_steps_confirm_comment": "プラグインが検出されたか確認",
    "plugins.create_next_steps_edit_comment": "{path} を編集して配線を追加",
    "plugins.help_search": "aegis-stack.io のプラグインディレクトリを検索します。",
    "plugins.help_arg_search_keyword": "検索キーワード（任意）",
    "plugins.search_failed": "プラグインディレクトリを読み込めませんでした：{error}",
    "plugins.search_browse": "ブラウザで見る：{url}",
    "plugins.search_no_results": "'{keyword}' に一致するプラグインはありません。",
    "plugins.search_empty": "まだ掲載されているプラグインはありません。",
    "plugins.search_title": "{url} のプラグイン",
    "plugins.search_col_aegis": "対応バージョン",
    "plugins.search_verified": "検証済み",
    "plugins.search_community": "コミュニティ",
    "plugins.search_installed": "インストール済み",
    "plugins.search_install_header": "追加するには：",
    # ── Guided setup (aegis init full-screen flow) ──────────
    "guided.welcome.title": "AEGIS STACK",
    "guided.welcome.tagline": "初日から本番運用できる Python アプリ。",
    "guided.welcome.body": "このガイド付きセットアップでは、各構成要素を簡単な説明とともに順に確認し、プロジェクトに必要なものを選べます。今必要なものだけを選んでください。残りは後から 'aegis add' で追加できます。",
    "guided.corestack.title": "すべてのプロジェクトに含まれる",
    "guided.corestack.body": "すべての Aegis プロジェクトはこの 2 つから始まります。連携済みで、すぐに実行できます。",
    "guided.sidebar.components": "コンポーネント",
    "guided.sidebar.services": "サービス",
    "guided.prompt.inference_placement": "Where does the local model server run?",
    "guided.prompt.inference_speech": "Run a speech server beside it?",
    "guided.prompt.inference_hearing": "Run a hearing server beside it?",
    "guided.prompt.inference_embeddings": "Run an embeddings server beside it?",
    "guided.prompt.worker_backend": "ワーカーバックエンドを選択",
    "guided.prompt.scheduler_backend": "スケジューラの永続化：再起動後もジョブ履歴を保持しますか？",
    "guided.prompt.database_engine": "{context} のデータベースエンジン",
    "guided.prompt.postgres_provider": "{context} の PostgreSQL ホスト",
    "guided.prompt.auth_level": "認証レベル",
    "guided.prompt.ai_framework": "AI フレームワーク",
    "guided.prompt.ai_providers": "AI プロバイダー：組み込むものを選択",
    "guided.prompt.ai_storage": "AI 会話の保存",
    "guided.prompt.ai_rag": "RAG を追加：自分のドキュメントやコードに基づくチャット？",
    "guided.prompt.ai_rag_embed": "Where does RAG embed?",
    "guided.prompt.ai_voice": "音声を追加：テキスト読み上げと音声認識？",
    "guided.note.one_datastore": "データストアはプロジェクトに1つ：ここで選んだエンジンがプロジェクトのデータベースになり、データを保存する他の機能もこれを共有します。",
    "guided.note.one_database_host": "データベースはプロジェクトに1つ：データを保存するすべての機能がこのホストを使います。",
    "guided.multi.hint": "好きなだけ選んでから「続行」を選んでください。",
    "guided.choice.add": "追加",
    "guided.choice.skip": "スキップ",
    "guided.screen.add_question": "{name} を追加しますか？",
    "guided.screen.too_small": "ターミナルが小さすぎます。最低 {w}x{h} に調整してください。",
    "guided.review.title": "構成内容",
    "guided.review.files_pane": "コンポーネントファイル",
    "guided.review.deps_pane": "依存関係",
    "guided.review.counts": "コンポーネントファイル {files} 個 · 依存関係 {deps} 個",
    "guided.building.title": "{name} をビルド中 …",
    "guided.building.preparing": "準備中 …",
    "guided.building.note": "1〜2 分かかることがあります。重い処理は uv が担います。",
    "guided.hint.building": "ビルド中 …",
    "guided.done.ready": "{name} の準備が整いました",
    "guided.done.body": "プロジェクトを生成し、依存関係をインストールしました。",
    "guided.done.next_steps": "次のステップ",
    "guided.done.project_structure": "プロジェクト構成",
    "guided.done.recreate": "このスタックはいつでも再生成できます",
    "guided.done.copy_note": "c を押してコピー。完了後、下に完全なコマンドが表示されます。",
    "guided.done.copied": "クリップボードにコピーしました ✓",
    # ── Guided setup: nav chrome + component/service blurbs ──
    "guided.choice.continue": "続行",
    "guided.header.label": "ガイド付きセットアップ",
    "guided.hint.move": "移動",
    "guided.hint.select": "選択",
    "guided.hint.toggle": "切り替え",
    "guided.hint.back": "戻る",
    "guided.hint.begin": "開始",
    "guided.hint.build": "生成",
    "guided.hint.next": "次へ",
    "guided.hint.finish": "完了",
    "guided.hint.quit": "終了",
    "guided.hint.services": "サービスへスキップ",
    "guided.hint.copy": "コマンドをコピー",
    "guided.hint.deps": "依存関係",
    "guided.hint.files": "ファイル",
    "guided.review.core": "コア：",
    "guided.review.infrastructure": "インフラ：",
    "guided.review.web_frontend": "Web frontend:",
    "guided.review.services": "サービス：",
    "guided.review.auto": "自動",
    "guided.review.build": "{name} を生成",
    "guided.review.more": "… ほか {n} 件",
    "guided.screen.requires": "必須：",
    "guided.screen.added_automatically": "（自動的に追加）",
    "guided.screen.pairs": "相性の良い組み合わせ：",
    "guided.screen.docs": "ドキュメント：",
    "component.backend.long": "あなたの API を提供する FastAPI アプリケーション。最初から非同期設計で、型付きルート、自動生成される OpenAPI ドキュメント、ヘルスチェック、そしてそれらをすべてカバーするテストスイートを備えています。",
    "component.frontend.long": "システムの稼働状況と、ここで選んだ各コンポーネントの状態をリアルタイムに表示する Flet ダッシュボード。独自のビューへ拡張できます。最初から最後まで Python で、JavaScript のビルドチェーンは不要です。",
    "component.worker.long": "バックグラウンドのタスク処理。バックエンドは arq（デフォルト）、Dramatiq、TaskIQ から選べます。メール送信、エクスポート、サードパーティ API 呼び出しなどの重い処理を切り離し、リクエストを高速に保ちます。Redis 上で動作し、自動的に追加されます。",
    "component.scheduler.long": "APScheduler を使ったバックグラウンドのタスクスケジューリングと cron ジョブ。クリーンアップ、レポート、ヘルスチェックなどの定期処理をスケジュール実行します。オプションのデータベース永続化により、ジョブ履歴を保持し、再起動後も残ります。",
    "component.database.long": "SQLModel ORM、Alembic マイグレーション、コネクションプーリングを備えた永続ストレージ。SQLite は開発用の設定不要なファイルデータベースを提供し、PostgreSQL は本番向けの選択肢です。ほとんどのサービスがこれを土台にしています。",
    "component.redis.long": "キャッシュおよびメッセージブローカーとして使われるインメモリデータストア。バックグラウンドのジョブキューやサービス間の pub/sub メッセージングを支え、リクエストハンドラーに高速な共有キャッシュを提供します。",
    "component.ingress.long": "Traefik によるリバースプロキシとトラフィックルーティング。サービスの自動検出、管理エンドポイントの保護、Let's Encrypt による任意の TLS を提供します。デプロイの玄関口です。",
    "component.observability.long": "Pydantic Logfire による分散トレーシング、メトリクス、ログ相関。アプリケーションを自動計装し、有効にしたコンポーネントに合わせて適応するので、本番環境の実際の挙動を把握できます。",
    "component.inference.long": "Serves open-weight models from your own machine. Its engine (Ollama, llama.cpp's llama-server, or Splash on a Mac) runs on the host by default, where it already lives, and the app reaches it over host.docker.internal; pick docker to ship Ollama or llama.cpp as a container instead. The AI service's local provider of the same name pulls it in, and it stands alone for a model server with no AI service.",
    "component.secrets.long": "Makes credentials writable without a restart: keys are stored encrypted in the database, read live by the webserver, worker and scheduler, and never shown again after saving (only their last four characters). A key set in .env still wins. Swap the backend later (Vault, a cloud secrets manager) without touching the code that reads keys.",
    "component.deploy.long": "アプリの実行場所をコンポーネントとして扱います。現在はホスト上の Docker Compose です。Docker ソケットに触れる唯一のコンテナとしてソケットプロキシを追加し、読み取り専用の問い合わせ (コンテナ、統計、ログ、ディスク) だけに応答します。Web サーバーがソケットを持たずに、Overseer が稼働状況を表示できます。",
    "component.mcp.long": "Serves the app's own registered tools to an outside assistant (Claude Desktop, Claude Code, a local model) over MCP, through FastMCP. A client sees only the tools granted in MCP_TOOLS, and never a write; every call is recorded with the client that made it.",
    "component.browser.long": "A Chromium the app drives over Playwright's remote protocol, in its own container: pages that need JavaScript, sign-ins, a bot that joins a meeting. The app ships only the Playwright client; the browser and its system libraries stay in the container.",
    "component.runner.long": "A queue of work the app asks of a coding agent, and the runner that answers it: a process on any machine with the repository and the agent's login, which claims a run over the API with a token of its own, runs a headless command for it in a fresh worktree, and posts back what it printed. Meetings asks its questions of it; any service can.",
    "component.storage.long": "An S3 backend for the object store every stack already has: documents, chat attachments, anything addressed by its content hash. Talks to any S3-compatible endpoint; the dev stack ships SeaweedFS in a container. Switching from the filesystem is a byte copy, never a migration.",
    "component.htmx.long": "Server-rendered pages with Jinja2, htmx, and Alpine.js, styled with Tailwind and DaisyUI, served at / by the existing webserver alongside the Flet dashboard at /dashboard. Ships a generic landing page ready to grow into your own pages.",
    "service.auth.long": "JWT 認証、セッション Cookie、リフレッシュトークンのローテーションを備えた完全なユーザー管理。3 つのレベル：基本のメール/パスワード、RBAC のロールと権限、マルチテナント組織。登録、ログイン、管理ダッシュボードのタブを含みます。",
    "service.ai.long": "完全な AI プラットフォーム：マルチプロバイダーのチャット、約 2000 モデルの LLM カタログ、利用状況分析を伴うコスト追跡、コードベースを理解する会話のための任意の RAG、任意の音声（TTS/STT）。フレームワークは Pydantic AI または LangChain から選べます。",
    "service.comms.long": "主要なプロバイダーを使ったメール、SMS、音声通話：メールは Resend、SMS と音声は Twilio。どちらも無料枠があるので、クレジットカードなしで始められます。",
    "service.insights.long": "GitHub、PyPI、Plausible Analytics、Reddit にまたがってプロジェクトの普及状況を自動的に追跡。スケジュールに沿って収集し、履歴を保存し、ダッシュボードで成長を可視化します。",
    "service.payment.long": "Stripe による決済処理：チェックアウトセッション、サブスクリプション、Webhook、返金。Stripe のテストモードはクレジットカード不要なので、本番前にフロー全体を構築できます。",
    "service.documents.long": "Durable storage for the paper an application accumulates: scans, statements, letters, forms. Bytes are addressed by their own content hash, so the same file uploaded twice is one document and one object, and moving to a bucket later is a copy rather than a migration.",
    "service.blog.long": "データベースに保存される投稿、タグ、下書き、ダッシュボード内のエディター UI を備えた、ファーストパーティの Markdown パブリッシング。投稿は frontmatter 付きのプレーン Markdown としてインポート・エクスポートできます。",
    # ── Guided setup: choice descriptions + build steps ──
    "guided.choice.name.in_memory": "インメモリ",
    "guided.choice.scheduler.memory": "永続化なし。再起動でジョブはリセットされます。迷ったらスキップ。",
    "guided.choice.scheduler.sqlite": "ジョブ履歴をファイルデータベースに永続化します。",
    "guided.choice.scheduler.postgres": "ジョブ履歴を永続化、本番グレード。",
    "guided.choice.inference.docker": "Run it as a container in the project's compose stack.",
    "guided.choice.inference.host": "Use the one already running on this machine. The default.",
    "guided.choice.inference_speech.none": "No speech server. The default.",
    "guided.choice.inference_speech.kokoro_fastapi": "Text to speech for ai[voice], where the model server runs.",
    "guided.choice.inference_hearing.none": "No hearing server. The default.",
    "guided.choice.inference_hearing.speaches": "Speech to text for ai[voice] (Parakeet), in its own container.",
    "guided.choice.inference_embeddings.none": "No embeddings server. The default.",
    "guided.choice.inference_embeddings.embeddings": "RAG's embedding model in its own container (llama.cpp): no torch in the app.",
    "guided.choice.rag_embedding.out": "No embedding model, and no torch, in the app. The default.",
    "guided.choice.rag_embedding.in_app.label": "In the app",
    "guided.choice.rag_embedding.in_app": "A sentence-transformers model in the app's own process.",
    "guided.choice.worker.arq": "シンプルでよくテストされた非同期ワーカー。設定は最小限。I/O バウンドのタスクに最適。デフォルト。",
    "guided.choice.worker.dramatiq": "マルチプロセスのアクターモデル。複数の OS プロセスが活きる CPU バウンドのタスクに最適。",
    "guided.choice.worker.taskiq": "非同期ネイティブ。キューごとのブローカーと、確認応答付きの Redis Streams トランスポートを使用します。",
    "guided.choice.db.sqlite": "設定不要のファイルデータベース。開発に最適。",
    "guided.choice.db.postgres": "本番グレード、コネクションプール対応。",
    "guided.choice.db_provider.container": "ローカルの postgres:16 コンテナ。開発・本番。",
    "guided.choice.db_provider.neon": (
        "サーバーレス Postgres：本番はクラウド、開発はローカルコンテナ。"
    ),
    "guided.choice.auth.basic": "メールとパスワード、JWT セッション付き。",
    "guided.choice.auth.rbac": "ロールと権限を追加します。",
    "guided.choice.auth.org": "マルチテナント組織。",
    "guided.choice.framework.pydantic_ai": "型付きで軽量。デフォルト。",
    "guided.choice.framework.langchain": "大きなエコシステム、豊富な統合。",
    "guided.choice.storage.memory": "履歴なし、設定不要。",
    "guided.choice.storage.sqlite": "チャット履歴をファイルデータベースに永続化します。",
    "guided.choice.storage.postgres": "永続的で本番グレード。",
    "guided.choice.provider.public.desc": "無料の公開エンドポイント",
    "guided.choice.provider.public.pricing": "無料、API キー不要",
    "guided.choice.provider.openai.desc": "GPT モデル",
    "guided.choice.provider.openai.pricing": "有料",
    "guided.choice.provider.anthropic.desc": "Claude モデル",
    "guided.choice.provider.anthropic.pricing": "有料",
    "guided.choice.provider.google.desc": "Gemini モデル",
    "guided.choice.provider.google.pricing": "無料枠（Flash のみ）",
    "guided.choice.provider.groq.desc": "高速な推論",
    "guided.choice.provider.groq.pricing": "無料枠",
    "guided.choice.provider.mistral.desc": "オープンモデル",
    "guided.choice.provider.mistral.pricing": "ほぼ有料",
    "guided.choice.provider.cohere.desc": "エンタープライズ重視",
    "guided.choice.provider.cohere.pricing": "無料枠は限定的",
    "guided.choice.provider.ollama.desc": "ローカル推論",
    "guided.choice.provider.ollama.pricing": "無料（ローカル）",
    "build.step.render": "プロジェクトファイルを生成中",
    "build.step.deps": "依存関係をインストール中",
    "build.step.env": "環境設定",
    "build.step.revisions": "モデルからリビジョンを生成中",
    "build.step.migrate": "マイグレーションを適用中",
    "build.step.llm": "LLM カタログを同期中",
    "build.step.format": "コードを整形中",
    # ── Deploy provision ──────────────────────────────────────────────
    "provision.help_opt_provider": "サーバーを作成するクラウドプロバイダー ({providers})",
    "provision.help_opt_size": "サーバータイプ (例: {sizes})",
    "provision.help_opt_region": "プロバイダーのロケーション (例: {regions})",
    "provision.help_opt_domain": "DNS プロバイダーでサーバーに向けるホスト名 (既定: sslip.io の名前)",
    "provision.help_opt_allowlist": "Overseer と管理パスに届くネットワーク (カンマ区切り、例 203.0.113.9/32)。デプロイのたびにサーバーへ書き込まれます",
    "provision.bad_allowlist": "ネットワークの一覧ではありません: {value} (カンマ区切り、例 203.0.113.9/32)",
    "provision.help_opt_dns": "--domain の DNS プロバイダー: {providers} (既定: キーが設定された最初のもの)",
    "provision.help_opt_ssh_key": "新しいサーバーの root に登録する公開鍵（既定：~/.ssh/id_ed25519.pub、id_ecdsa.pub、id_rsa.pub のうち最初にあるもの）",
    "provision.no_ssh_key": "{dir} に SSH 公開鍵が見つかりません（{names} を探しました）。--ssh-key で指定してください。",
    "provision.help_opt_email": "Let's Encrypt が HTTPS 証明書を登録するアドレス（既定：プロジェクトの author_email）",
    "provision.email_required": "HTTPS には Let's Encrypt 用のメールアドレスが必要ですが、プロジェクトの author_email はまだ仮の値です。--email で指定してください。",
    "provision.unknown_provider": "未対応のプロバイダー: {provider}。対応: {supported}",
    "provision.token_missing": "先に環境変数 {env} を設定してください。呼び出し時に読み取られ、保存も表示もされません。",
    "provision.using_token": "{env} {masked} を使用",
    "provision.already_ready": (
        "このプロジェクトには作成済みのサーバー ({ip}) があります。デプロイは 'aegis deploy'、削除は 'aegis deploy-destroy' を実行してください。"
    ),
    "provision.resuming": "{name} の作成を再開します",
    "provision.price.hetzner": (
        "{size} ({region}): 月額 EUR {price} (税込)、別途 Hetzner の IPv4 アドレス料金"
    ),
    "provision.price.digitalocean": "{size} in {region}: USD {price}/month before tax",
    "provision.confirm": "このサーバーを {provider} アカウントに作成しますか?",
    "provision.cancelled": "キャンセルしました。何も作成されていません。",
    "provision.ssh_key_created": "SSH 鍵 {id} をアップロードしました",
    "provision.firewall_created": "Created cloud firewall {id} (in: SSH, HTTP, HTTPS)",
    "provision.server_created": "サーバー {id} を {ip} に作成しました (.aegis/deploy.yml に記録)",
    "provision.waiting_running": "サーバーの起動を待っています...",
    "provision.not_running": "サーバーが時間内に 'running' になりませんでした。",
    "provision.waiting_ssh": "{ip} の SSH を待っています...",
    "provision.ssh_timeout": "{ip} の SSH が時間内に応答しませんでした。",
    "provision.waiting_cloud_init": "サーバーのセットアップ (cloud-init) の完了を待っています...",
    "provision.cloud_init_failed": (
        "{ip} でサーバーのセットアップ (cloud-init) に失敗しました。確認: ssh root@{ip} cloud-init status --long"
    ),
    "provision.dns_created": "DNS レコード {hostname} -> {ip} を作成しました",
    "provision.waiting_dns": "{hostname} の名前解決を待っています...",
    "provision.dns_timeout": "{hostname} が時間内にサーバーへ解決されませんでした。",
    "provision.ready": "サーバーの準備完了: {hostname}。'aegis deploy' に引き継ぎます。",
    "provision.partial_title": "作成を中断しました。アカウントには次のリソースがあります:",
    "provision.created_server": "サーバー {id} '{name}' ({ip}, {size}, {region})",
    "provision.created_ssh_key": "SSH 鍵 {id}",
    "provision.created_firewall": "cloud firewall {id}",
    "provision.created_dns": "DNS A レコード {hostname}",
    "provision.offer_delete": "今すぐ削除しますか?",
    "provision.cleanup_failed": "クリーンアップに失敗しました: {error}",
    "provision.cleaned_up": "削除しました。この実行で作成したものはアカウントに残っていません。",
    "provision.resume_hint": (
        "再開するには 'aegis deploy-provision' を再実行、削除するには 'aegis deploy-destroy' を実行してください。"
    ),
    "provision.nothing_to_destroy": ".aegis/deploy.yml に作成済みサーバーの記録がありません。",
    "provision.nothing_to_resume": ".aegis/deploy.yml に途中で止まった作成はありません。再開するものはなく、新しいサーバーも作成しません。",
    "provision.first_deploy_failed": "最初のデプロイに失敗しました。理由は出力に表示されています。",
    "provision.destroy_title": "次を完全に削除します:",
    "provision.destroy_confirm": "確認のためサーバー名 ({name}) を入力してください",
    "provision.destroy_cancelled": "名前が一致しません。何も削除されていません。",
    "provision.destroyed": "削除しました。.aegis/deploy.yml の記録は削除済みになっています。",
    "provision.help_opt_confirm": (
        "The server name, typed in advance: skips the prompt, and must still match"
    ),
    # ── Deploy agent ──────────────────────────────────────────────────
    "deploy_agent.no_redis": (
        "Waiting for the project's Redis at {url} ({error}). It answers once the stack is up (make serve); elsewhere, set REDIS_URL_LOCAL."
    ),
    "deploy_agent.listening": (
        "Listening for Overseer deploy requests on {url} (tokens here for: {providers}). Ctrl-C stops."
    ),
    "deploy_agent.stopping": "Stopped listening.",
    "deploy_agent.request": "{action}, asked by {by}",
    "deploy_agent.done": "{action} done",
    "deploy_agent.unreadable": "Skipped a request that could not be read.",
    "deploy_agent.no_provider": "Refused: no provider to use the request's token with.",
    "deploy_agent.no_history": "This project keeps no deploy history.",
    "deploy_agent.stale": (
        "This request waited {minutes} minutes for the deploy agent; ask again from the Overseer."
    ),
    "deploy_agent.price_changed": (
        "The price is now {price}, not the {confirmed} you confirmed. Nothing was created; get a new price."
    ),
    "deploy_agent.command_failed": "{command} failed (exit {code})",
    "deploy_agent.stopped": "The deploy agent stopped before this finished.",
    "deploy_agent.another": (
        "Another deploy agent (pid {pid}, in {root}) already listens for this project: stop it first."
    ),
}
