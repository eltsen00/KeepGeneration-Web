import os
import re
import threading
import time
import uuid
from flask import Flask, render_template, request, send_from_directory, abort, url_for, jsonify
from datetime import datetime
from PIL import Image
from KeepSultan import KeepSultanApp, KeepConfig, NumberRange, TimeRange

# 防止 Pillow 解压炸弹（限制最大像素数约 1600 万像素 / 4000x4000）
Image.MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGE_DIMENSION = 4096
RESULT_FILENAME_RE = re.compile(r'^result_[0-9a-f]{32}\.png$')

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or os.urandom(32).hex()
app.config['UPLOAD_FOLDER'] = 'static/uploads'
app.config['OUTPUT_FOLDER'] = 'static/output'
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  # 5MB限制
app.config['FILE_MAX_AGE_SECONDS'] = int(os.environ.get('FILE_MAX_AGE_SECONDS', 1 * 60 * 60))
app.config['CLEANUP_INTERVAL_SECONDS'] = int(os.environ.get('CLEANUP_INTERVAL_SECONDS', 30 * 60))

DEFAULT_AVATAR = 'static/default_avatar.png'
MAP_PRESETS = {
    '通用地图（无明显地理标识）': 'static/maps/default.png',
    'SYSU东校园体育场1': 'static/maps/map6.png',
    'SYSU东校园体育场2': 'static/maps/map15.png',
    'SYSU东校园体育场3': 'static/maps/map16.png',
    'SYSU东校园体育场4': 'static/maps/map17.png',
    'SYSU东校园体育场5': 'static/maps/map18.png',
    'SYSU东校园体育场6': 'static/maps/map19.png',
    'SYSU东校园体育场7': 'static/maps/map20.png',
    'SYSU东校园环形大圈': 'static/maps/map7.png',
    '大学城中环路': 'static/maps/map13.png',
    'SYSU南校园英东体育场': 'static/maps/map4.png',
    'SYSU南校园大圈': 'static/maps/map1.png',
    'SYSU南校园小圈': 'static/maps/map2.png',
    'SYSU南校园中轴线': 'static/maps/map3.png',
    'SYSU南校园珠江南岸': 'static/maps/map5.png',
    '二沙岛': 'static/maps/map12.png',
    '花城广场': 'static/maps/map14.png',
    'SYSU珠海校区': 'static/maps/map8.png',
    '苏州大学': 'static/maps/map9.png',
    '中央财经大学': 'static/maps/map10.png',
    '中南大学': 'static/maps/map11.png'
}

# 创建必要目录
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs(app.config['OUTPUT_FOLDER'], exist_ok=True)


def cleanup_old_files(folder_path: str, max_age_seconds: int):
    now = time.time()
    for root, _, files in os.walk(folder_path):
        for filename in files:
            file_path = os.path.join(root, filename)
            try:
                if not os.path.isfile(file_path):
                    continue
                if now - os.path.getmtime(file_path) > max_age_seconds:
                    os.remove(file_path)
                    app.logger.info("Removed stale file: %s", file_path)
            except FileNotFoundError:
                continue
            except Exception as exc:
                app.logger.warning("Failed to remove file %s: %s", file_path, exc)


def start_cleanup_scheduler():
    def _run_cleanup_loop():
        while True:
            try:
                max_age = app.config['FILE_MAX_AGE_SECONDS']
                for folder in (app.config['UPLOAD_FOLDER'], app.config['OUTPUT_FOLDER']):
                    cleanup_old_files(folder, max_age)
            except Exception as exc:
                app.logger.error("Error during scheduled cleanup: %s", exc)
            time.sleep(app.config['CLEANUP_INTERVAL_SECONDS'])

    thread = threading.Thread(target=_run_cleanup_loop, daemon=True, name="cleanup-worker")
    thread.start()
    return thread


if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
    start_cleanup_scheduler()

# 默认配置
DEFAULT_CONFIG = {
    "template": "static/default_template.png",
    "map": "static/maps/default.png",
    "username": "Keep User",
    "date": datetime.now().strftime("%Y-%m-%d"),
    "end_time": datetime.now().strftime("%H:%M"),
    "location": "广州市",
    "weather": "多云",
    "temperature": "20°C",
    "total_km": [4.02, 4.3],
    "sport_time": ["00:23:00", "00:25:00"],
    "total_time": ["00:27:00", "00:31:00"],
    "cumulative_climb": [90, 96],
    "average_cadence": [90, 99],
    "exercise_load": [70, 90]
}

@app.route('/', methods=['GET'])
def index():
    return render_template('index.html', default_config=DEFAULT_CONFIG, map_presets=MAP_PRESETS)

def handle_upload(field_name: str, file_type: str) -> str|None:
    if field_name not in request.files:
        return None
    file = request.files[field_name]
    if file.filename == '' or file.filename is None:
        return None
    if not allowed_file(file.filename):
        raise ValueError("不支持的图片格式，仅允许 png/jpg/jpeg/webp")
    with Image.open(file.stream) as img:
        if img.width > MAX_IMAGE_DIMENSION or img.height > MAX_IMAGE_DIMENSION:
            raise ValueError(f"图片分辨率过大（单边不可超过 {MAX_IMAGE_DIMENSION}px）")
        rgba = img.convert("RGBA")
        filename = f"{file_type}_{uuid.uuid4().hex}.png"
        save_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        rgba.save(save_path, format="PNG")
        return save_path

def allowed_file(filename: str) -> bool:
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in {'png', 'jpg', 'jpeg', 'webp'}

def generate_image(template_path: str, map_path: str, avatar_path: str, params: dict, output_path: str):
    cfg = KeepConfig(
        template=template_path,
        map=map_path,
        avatar=avatar_path,
        username=params['username'],
        date=params['date'].replace('-', '/'),
        location=params['location'],
        weather=params['weather'],
        temperature=params['temperature'],
        end_time=params['end_time'],
        total_km=NumberRange(params['total_km'][0], params['total_km'][1], 2),
        sport_time=TimeRange(params['sport_time'][0], params['sport_time'][1]),
        total_time=TimeRange(params['total_time'][0], params['total_time'][1]),
        cumulative_climb=NumberRange(params['cumulative_climb'][0], params['cumulative_climb'][1], 0),
        average_cadence=NumberRange(params['average_cadence'][0], params['average_cadence'][1], 0),
        exercise_load=NumberRange(params['exercise_load'][0], params['exercise_load'][1], 0)
    )
    
    ks = KeepSultanApp(cfg)
    
    # 生成图片
    ks.process()
    ks.save(output_path)

@app.route('/api/generate', methods=['POST'])
def api_generate():
    map_uploaded_path = None
    avatar_uploaded_path = None
    try:
        # 处理文件上传
        map_uploaded_path = handle_upload('custom_map', 'map')
        avatar_uploaded_path = handle_upload('avatar', 'avatar')

        # 确定最终地图路径
        if map_uploaded_path:
            map_path = map_uploaded_path
        else:
            map_selection = request.form.get('map_preset')
            if map_selection and map_selection in MAP_PRESETS:
                map_path = MAP_PRESETS.get(map_selection)
            else:
                map_path = DEFAULT_CONFIG['map']

        # 确定最终头像路径
        if avatar_uploaded_path:
            avatar_path = avatar_uploaded_path
        else:
            avatar_path = DEFAULT_AVATAR

        # 获取表单参数（严格去空白并限制文本长度）
        def get_val(key, default, max_len=64):
            val = request.form.get(key)
            if val is not None:
                val = val.strip()[:max_len]
            return val if val else default

        form_data = {
            'username': get_val('username', DEFAULT_CONFIG['username']),
            'date': get_val('date', DEFAULT_CONFIG['date']),
            'location': get_val('location', DEFAULT_CONFIG['location']),
            'weather': get_val('weather', DEFAULT_CONFIG['weather']),
            'temperature': get_val('temperature', DEFAULT_CONFIG['temperature']),
            'end_time': get_val('end_time', DEFAULT_CONFIG['end_time']),
            'total_km': [
                float(get_val('total_km_min', DEFAULT_CONFIG['total_km'][0])),
                float(get_val('total_km_max', DEFAULT_CONFIG['total_km'][1]))
            ],
            'sport_time': [
                get_val('sport_time_min', DEFAULT_CONFIG['sport_time'][0]),
                get_val('sport_time_max', DEFAULT_CONFIG['sport_time'][1])
            ],
            'total_time': [
                get_val('total_time_min', DEFAULT_CONFIG['total_time'][0]),
                get_val('total_time_max', DEFAULT_CONFIG['total_time'][1])
            ],
            'cumulative_climb': [
                int(get_val('cumulative_climb_min', DEFAULT_CONFIG['cumulative_climb'][0])),
                int(get_val('cumulative_climb_max', DEFAULT_CONFIG['cumulative_climb'][1]))
            ],
            'average_cadence': [
                int(get_val('average_cadence_min', DEFAULT_CONFIG['average_cadence'][0])),
                int(get_val('average_cadence_max', DEFAULT_CONFIG['average_cadence'][1]))
            ],
            'exercise_load': [
                int(get_val('exercise_load_min', DEFAULT_CONFIG['exercise_load'][0])),
                int(get_val('exercise_load_max', DEFAULT_CONFIG['exercise_load'][1]))
            ]
        }

        # 使用不可预测的随机 UUID 文件名，避免隐私窥探与并发覆盖
        output_filename = f"result_{uuid.uuid4().hex}.png"
        output_path = os.path.join(app.config['OUTPUT_FOLDER'], output_filename)
        
        generate_image(
            DEFAULT_CONFIG['template'],
            map_path or DEFAULT_CONFIG['map'],
            avatar_path,
            form_data,
            output_path
        )
        
        return jsonify({
            "success": True,
            "image_url": url_for('download', filename=output_filename),
            "download_url": url_for('download', filename=output_filename)
        })

    except (ValueError, Image.DecompressionBombError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception:
        app.logger.exception("Failed to generate Keep screenshot")
        return jsonify({"success": False, "error": "生成失败，请检查输入参数或图片格式"}), 500
    finally:
        # 立即清理临时上传图片，避免占盘或残留用户隐私
        for tmp_path in (map_uploaded_path, avatar_uploaded_path):
            if tmp_path and os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

@app.route('/download/<filename>', methods=['GET'])
def download(filename):
    if not RESULT_FILENAME_RE.match(filename):
        abort(404)
    return send_from_directory(
        app.config['OUTPUT_FOLDER'],
        filename,
        as_attachment=True,
        download_name=f"keep_result_{datetime.now().strftime('%Y%m%d')}.png"
    )

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5010, debug=False)