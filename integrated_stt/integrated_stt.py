import whisper
import speech_recognition as sr
import numpy as np
import threading
import time
from scipy import signal
from collections import deque
import socket
import base64
import wave
import struct
import array

class RTSPAudioRecorder:
    """Класс для получения аудио с кастомного микрофона через RTSP"""
    def __init__(self, host, port=554, username="igsound", password="igsound"):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.rtsp_socket = None
        self.rtp_socket = None
        self.session_id = None
        self.cseq = 1
        self.audio_buffer = bytearray()
        self.recording = False
        
        # Параметры аудио из настроек устройства
        self.sample_rate = 24000  # 24000 Гц
        self.channels = 1  # моно
        self.sample_width = 2  # 16-bit PCM = 2 байта
        self.payload_type = 96  # Из SDP: a=rtpmap:96 L16/24000/1
        
    def get_auth_header(self):
        """Генерация заголовка авторизации Basic Auth"""
        credentials = f"{self.username}:{self.password}"
        encoded_credentials = base64.b64encode(credentials.encode()).decode()
        return f"Authorization: Basic {encoded_credentials}"
    
    def send_rtsp_command(self, command, headers, body=""):
        """Отправка RTSP команды и получение ответа"""
        request = f"{command} rtsp://{self.host}:{self.port}/ RTSP/1.0\r\n"
        request += f"CSeq: {self.cseq}\r\n"
        request += "\r\n".join(headers)
        if body:
            request += f"\r\nContent-Length: {len(body)}\r\n\r\n{body}"
        else:
            request += "\r\n"
        
        self.rtsp_socket.send(request.encode())
        
        # Получение ответа
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self.rtsp_socket.recv(1024)
            if not chunk:
                break
            response += chunk
        
        self.cseq += 1
        return response.decode()
    
    def setup_rtp(self):
        """Настройка RTP сокета для приема аудиоданных"""
        self.rtp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rtp_socket.bind(('0.0.0.0', 0))  # Случайный свободный порт
        client_port = self.rtp_socket.getsockname()[1]
        return client_port
    
    def parse_rtp_packet(self, data):
        """Парсинг RTP пакета согласно RFC 3550"""
        if len(data) < 12:
            return None, None
            
        # Парсим заголовок
        version_p_x_cc = data[0]
        payload_type = data[1] & 0x7F  # PT (7 bits)
        sequence_number = struct.unpack('>H', data[2:4])[0]
        timestamp = struct.unpack('>I', data[4:8])[0]
        ssrc = struct.unpack('>I', data[8:12])[0]
        
        # Проверяем тип полезной нагрузки
        if payload_type != self.payload_type:
            print(f"Предупреждение: неожиданный PT {payload_type}, ожидался {self.payload_type}")
        
        # Извлекаем аудиоданные (после 12-байтного заголовка)
        audio_data = data[12:]
        
        return audio_data, sequence_number
    
    def convert_audio_data(self, raw_data):
        """Конвертация сырых аудиоданных в правильный формат"""
        try:
            # Преобразуем байты в массив 16-битных целых чисел
            audio_array = array.array('h')
            audio_array.frombytes(raw_data)
            
            # Конвертируем из big-endian в little-endian если нужно
            if audio_array.itemsize == 2:
                audio_array.byteswap()
            
            return audio_array.tobytes()
            
        except Exception as e:
            print(f"Ошибка конвертации аудио: {e}")
            return raw_data
    
    def receive_rtp_packets(self):
        """Поток для приема RTP пакетов (без лишних логов)"""
        while self.recording:
            try:
                data, addr = self.rtp_socket.recvfrom(4096)
                
                # Парсим RTP пакет
                audio_payload, sequence_number = self.parse_rtp_packet(data)
                
                if audio_payload:
                    # Конвертируем аудиоданные
                    converted_audio = self.convert_audio_data(audio_payload)
                    self.audio_buffer.extend(converted_audio)
                        
            except socket.timeout:
                continue
            except Exception as e:
                if self.recording:
                    pass  # Убираем логи ошибок
    
    def start_rtsp_connection(self):
        """Устанавливает RTSP соединение"""
        try:
            # Инициализация RTSP соединения
            self.rtsp_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.rtsp_socket.connect((self.host, self.port))
            self.rtsp_socket.settimeout(10)
            
            # 1. Команда OPTIONS
            response = self.send_rtsp_command("OPTIONS", [
                "User-Agent: Python RTSP Client"
            ])
            
            # Если требуется аутентификация
            if "401 Unauthorized" in response:
                response = self.send_rtsp_command("OPTIONS", [
                    "User-Agent: Python RTSP Client",
                    self.get_auth_header()
                ])
            
            # 2. Команда DESCRIBE
            response = self.send_rtsp_command("DESCRIBE", [
                "User-Agent: Python RTSP Client",
                self.get_auth_header(),
                "Accept: application/sdp"
            ])
            
            # 3. Настройка RTP сокета
            client_port = self.setup_rtp()
            self.rtp_socket.settimeout(1)
            
            # 4. Команда SETUP
            response = self.send_rtsp_command("SETUP", [
                "User-Agent: Python RTSP Client",
                self.get_auth_header(),
                f"Transport: RTP/AVP;unicast;client_port={client_port}-{client_port + 1}"
            ])
            
            # Извлекаем Session ID из ответа
            for line in response.splitlines():
                if line.startswith('Session:'):
                    self.session_id = line.split(';')[0].split(':')[1].strip()
                    break
            
            # 5. Команда PLAY
            response = self.send_rtsp_command("PLAY", [
                "User-Agent: Python RTSP Client",
                self.get_auth_header(),
                f"Session: {self.session_id}",
                "Range: npt=0.000-"
            ])
            
            return True
            
        except Exception as e:
            print(f"Ошибка подключения RTSP: {e}")
            return False
    
    def start_recording(self):
        """Начинает запись аудио"""
        if not self.start_rtsp_connection():
            return False
            
        # Запускаем прием RTP пакетов в отдельном потоке
        self.recording = True
        self.rtp_thread = threading.Thread(target=self.receive_rtp_packets)
        self.rtp_thread.daemon = True
        self.rtp_thread.start()
        
        print("🎤 Запись с кастомного микрофона начата")
        return True
    
    def stop_recording(self):
        """Останавливает запись"""
        self.recording = False
        
        # 6. Команда TEARDOWN
        if self.session_id and self.rtsp_socket:
            try:
                response = self.send_rtsp_command("TEARDOWN", [
                    "User-Agent: Python RTSP Client",
                    self.get_auth_header(),
                    f"Session: {self.session_id}"
                ])
                print(f"TEARDOWN ответ: {response.splitlines()[0]}")
            except:
                pass
        
        self.cleanup()
        print("⏹️ Запись с кастомного микрофона остановлена")
    
    def get_audio_chunk(self, chunk_size):
        """Получает кусок аудио данных для обработки"""
        if len(self.audio_buffer) >= chunk_size:
            chunk = bytes(self.audio_buffer[:chunk_size])
            self.audio_buffer = self.audio_buffer[chunk_size:]
            return chunk
        return None
    
    def cleanup(self):
        """Очистка ресурсов"""
        self.recording = False
        if self.rtsp_socket:
            self.rtsp_socket.close()
        if self.rtp_socket:
            self.rtp_socket.close()


class IntegratedSTT:
    """Интегрированный STT с кастомным микрофоном"""
    def __init__(self, whisper_model_size="base", rtsp_host="192.168.1.197", 
                 rtsp_username="igsound", rtsp_password="igsound"):
        """Инициализация интегрированного STT"""
        print("🔄 Инициализация интегрированного STT с кастомным микрофоном...")
        
        # Whisper
        print("📥 Загружаем Whisper...")
        self.whisper_model = whisper.load_model(whisper_model_size)
        print("✅ Whisper готов")
        
        # Google
        print("📥 Настраиваем Google...")
        self.google_recognizer = sr.Recognizer()
        print("✅ Google готов")
        
        # Кастомный микрофон
        print("📥 Настраиваем кастомный микрофон...")
        self.rtsp_recorder = RTSPAudioRecorder(
            host=rtsp_host,
            username=rtsp_username,
            password=rtsp_password
        )
        print("✅ Кастомный микрофон готов")
        
        # Настройки аудио (адаптированные под RTSP)
        self.RTSP_SAMPLE_RATE = 24000  # Частота дискретизации RTSP
        self.TARGET_SAMPLE_RATE = 16000  # Целевая частота для STT
        self.CHUNK_SIZE = 1024
        self.CHANNELS = 1
        self.SAMPLE_WIDTH = 2
        
        # Настройки для детекции речи (экстремально строгие для RTSP микрофона)
        self.SILENCE_THRESHOLD = 0.08  # Еще больше увеличиваем порог
        self.SPEECH_END_THRESHOLD = 0.05  # Отдельный порог для окончания речи
        self.MIN_SPEECH_LENGTH = 3.0  # Увеличиваем минимальную длину речи до 3 секунд
        self.MAX_SILENCE_GAP = 0.8  # Уменьшаем паузу для завершения речи
        self.BUFFER_SIZE = 30  # Увеличиваем буфер для предварительной записи
        self.PRE_RECORD_BUFFER = 3  # Минимальная предварительная запись
        self.NOISE_FILTER_THRESHOLD = 0.02  # Увеличиваем порог для фильтрации шумов
        self.MIN_ENERGY_THRESHOLD = 0.03  # Увеличиваем минимальную энергию
        self.SPEECH_CONFIRMATION_FRAMES = 8  # Увеличиваем количество кадров для подтверждения
        self.BACKGROUND_NOISE_LEVEL = 0.01  # Уровень фонового шума
        self.ADAPTIVE_THRESHOLD_FACTOR = 3.0  # Увеличиваем коэффициент для адаптивного порога
        self.SPECTRAL_CENTROID_THRESHOLD = 1000  # Порог спектрального центроида для речи
        self.SPECTRAL_ROLLOFF_THRESHOLD = 3000  # Порог спектрального rolloff для речи
        self.MAX_RECORDING_LENGTH = 30.0  # Максимальная длина записи в секундах
        
        self.setup_filters()
        
        # Состояние
        self.is_recording = False
        self.audio_buffer = deque(maxlen=int(self.RTSP_SAMPLE_RATE * self.BUFFER_SIZE / self.CHUNK_SIZE))
        self.pre_record_buffer = deque(maxlen=self.PRE_RECORD_BUFFER)  # Буфер для предварительной записи
        self.speech_started = False
        self.speech_frames = []
        self.silence_frames = 0
        self.processing = False
        self.speech_confirmation_count = 0  # Счетчик подтверждения речи
        self.background_noise_samples = deque(maxlen=50)  # Буфер для измерения фонового шума
        self.adaptive_threshold = self.SILENCE_THRESHOLD  # Адаптивный порог
        self.speech_validation_buffer = deque(maxlen=10)  # Буфер для валидации речи
        self.speech_start_time = None  # Время начала записи речи
        
        print("🚀 Интегрированный STT готов!")
        print("=" * 50)
    
    def setup_filters(self):
        """Настройка фильтров для конвертации частоты дискретизации и русского языка"""
        # Фильтр для понижения частоты дискретизации с 24000 до 16000
        nyquist_original = self.RTSP_SAMPLE_RATE / 2
        nyquist_target = self.TARGET_SAMPLE_RATE / 2
        
        # Оптимизируем частотный диапазон для русского языка
        low = 200 / nyquist_original  # Расширяем низкие частоты
        high = 4000 / nyquist_original  # Расширяем высокие частоты для русских согласных
        self.b, self.a = signal.butter(4, [low, high], btype='band')
        
        # Убеждаемся, что коэффициенты имеют правильный тип данных
        self.b = self.b.astype(np.float32)
        self.a = self.a.astype(np.float32)
        
        # Коэффициент децимации
        self.decimation_factor = self.RTSP_SAMPLE_RATE // self.TARGET_SAMPLE_RATE
    
    def update_adaptive_threshold(self, rms_energy):
        """Обновляет адаптивный порог на основе фонового шума"""
        # Добавляем текущую энергию в буфер фонового шума
        self.background_noise_samples.append(rms_energy)
        
        if len(self.background_noise_samples) >= 10:
            # Вычисляем средний уровень фонового шума
            avg_background = np.mean(list(self.background_noise_samples))
            
            # Устанавливаем адаптивный порог как фоновый шум + коэффициент
            self.adaptive_threshold = max(
                avg_background * self.ADAPTIVE_THRESHOLD_FACTOR,
                self.SILENCE_THRESHOLD
            )
            
            # Ограничиваем максимальный порог
            self.adaptive_threshold = min(self.adaptive_threshold, 0.15)
    
    def analyze_spectral_features(self, audio_float):
        """Анализирует спектральные характеристики аудио"""
        try:
            # Вычисляем спектр
            fft = np.fft.fft(audio_float)
            magnitude = np.abs(fft[:len(fft)//2])
            freqs = np.fft.fftfreq(len(audio_float), 1/self.TARGET_SAMPLE_RATE)[:len(fft)//2]
            
            # Спектральный центроид (средняя частота)
            spectral_centroid = np.sum(freqs * magnitude) / np.sum(magnitude)
            
            # Спектральный rolloff (частота, ниже которой находится 85% энергии)
            cumsum = np.cumsum(magnitude)
            rolloff_idx = np.where(cumsum >= 0.85 * cumsum[-1])[0]
            spectral_rolloff = freqs[rolloff_idx[0]] if len(rolloff_idx) > 0 else 0
            
            # Спектральная плотность в речевом диапазоне (300-3400 Гц)
            speech_mask = (freqs >= 300) & (freqs <= 3400)
            speech_energy = np.sum(magnitude[speech_mask])
            total_energy = np.sum(magnitude)
            speech_ratio = speech_energy / total_energy if total_energy > 0 else 0
            
            return {
                'spectral_centroid': spectral_centroid,
                'spectral_rolloff': spectral_rolloff,
                'speech_ratio': speech_ratio
            }
        except Exception as e:
            print(f"Ошибка спектрального анализа: {e}")
            return {
                'spectral_centroid': 0,
                'spectral_rolloff': 0,
                'speech_ratio': 0
            }
    
    def validate_speech_quality(self, audio_data):
        """Валидирует качество речи перед началом записи"""
        try:
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # Анализируем спектральные характеристики
            spectral_features = self.analyze_spectral_features(audio_float)
            
            # Проверяем, что это действительно речь
            is_speech_like = (
                spectral_features['spectral_centroid'] > 500 and  # Минимальный центроид
                spectral_features['spectral_centroid'] < 3500 and  # Максимальный центроид
                spectral_features['speech_ratio'] > 0.2 and  # Минимум 20% энергии в речевом диапазоне
                spectral_features['spectral_rolloff'] > 1000  # Минимальный rolloff
            )
            
            # Проверяем стабильность сигнала
            rms = np.sqrt(np.mean(audio_float**2))
            is_stable = rms > (self.adaptive_threshold * 1.5)  # Стабильно выше порога
            
            return is_speech_like and is_stable
            
        except Exception as e:
            print(f"Ошибка валидации речи: {e}")
            return False
    
    def correct_english_to_russian(self, text):
        """Пытается исправить очевидно английские слова на русские"""
        try:
            # Словарь для замены часто неправильно распознаваемых слов
            corrections = {
                # Общие английские слова, которые часто распознаются вместо русских
                "hello": "привет",
                "hi": "привет", 
                "yes": "да",
                "no": "нет",
                "ok": "окей",
                "okay": "окей",
                "thanks": "спасибо",
                "thank you": "спасибо",
                "please": "пожалуйста",
                "sorry": "извините",
                "excuse me": "извините",
                "good": "хорошо",
                "bad": "плохо",
                "very": "очень",
                "much": "много",
                "little": "мало",
                "big": "большой",
                "small": "маленький",
                "new": "новый",
                "old": "старый",
                "good morning": "доброе утро",
                "good evening": "добрый вечер",
                "good night": "спокойной ночи",
                "how are you": "как дела",
                "what": "что",
                "where": "где",
                "when": "когда",
                "why": "почему",
                "how": "как",
                "who": "кто",
                "which": "который",
                "this": "это",
                "that": "то",
                "here": "здесь",
                "there": "там",
                "now": "сейчас",
                "today": "сегодня",
                "tomorrow": "завтра",
                "yesterday": "вчера",
                "time": "время",
                "day": "день",
                "night": "ночь",
                "morning": "утро",
                "evening": "вечер",
                "week": "неделя",
                "month": "месяц",
                "year": "год",
                "hour": "час",
                "minute": "минута",
                "second": "секунда"
            }
            
            text_lower = text.lower()
            corrected_text = text
            
            # Заменяем слова из словаря
            for english_word, russian_word in corrections.items():
                if english_word in text_lower:
                    # Заменяем с сохранением регистра
                    import re
                    pattern = re.compile(re.escape(english_word), re.IGNORECASE)
                    corrected_text = pattern.sub(russian_word, corrected_text)
            
            return corrected_text
            
        except Exception as e:
            print(f"Ошибка исправления текста: {e}")
            return text
    
    def filter_russian_only(self, text):
        """Фильтрует текст, оставляя только русские символы и слова"""
        try:
            import re
            # Строгая фильтрация - оставляем только русские буквы, цифры, пробелы и знаки препинания
            russian_pattern = re.compile(r'[а-яёА-ЯЁ0-9\s\.,!?;:\-\(\)]+')
            filtered_text = russian_pattern.findall(text)
            result = ''.join(filtered_text).strip()
            
            # Удаляем лишние пробелы
            result = re.sub(r'\s+', ' ', result)
            
            return result if result else ""
            
        except Exception as e:
            print(f"Ошибка фильтрации русского текста: {e}")
            return text
    
    def is_russian_text(self, text):
        """Проверяет, является ли текст русским"""
        try:
            import re
            # Подсчитываем русские символы
            russian_chars = len(re.findall(r'[а-яёА-ЯЁ]', text))
            total_chars = len(re.findall(r'[а-яёА-ЯЁa-zA-Z]', text))
            
            if total_chars == 0:
                # Если нет букв, проверяем наличие цифр и знаков препинания
                return len(text.strip()) > 0
            
            # Если более 80% символов русские, считаем текст русским (строгий порог)
            russian_ratio = russian_chars / total_chars
            return russian_ratio >= 0.8
            
        except Exception as e:
            print(f"Ошибка проверки русского текста: {e}")
            return False  # В случае ошибки считаем текст невалидным
    
    def resample_audio(self, audio_data):
        """Конвертирует аудио с 24000 Гц на 16000 Гц с улучшенной обработкой"""
        try:
            # Преобразуем байты в numpy массив
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # Удаляем DC компонент
            audio_float = audio_float - np.mean(audio_float)
            
            # Дополнительная фильтрация шумов
            # Применяем медианный фильтр для удаления импульсных шумов
            if len(audio_float) > 5:
                from scipy.ndimage import median_filter
                audio_float = median_filter(audio_float, size=3)
            
            # Дополнительное сглаживание для уменьшения высокочастотных шумов
            if len(audio_float) > 10:
                from scipy.ndimage import uniform_filter1d
                audio_float = uniform_filter1d(audio_float, size=2)
            
            # Применяем полосовой фильтр (исправляем проблему с типами данных)
            filtered_audio = signal.filtfilt(self.b, self.a, audio_float).astype(np.float32)
            
            # Применяем оконную функцию для уменьшения артефактов
            window = signal.windows.hann(len(filtered_audio))
            filtered_audio = filtered_audio * window
            
            # Децимация (понижение частоты дискретизации)
            resampled_audio = filtered_audio[::self.decimation_factor]
            
            # Улучшенная нормализация
            if np.max(np.abs(resampled_audio)) > 0:
                max_val = np.max(np.abs(resampled_audio))
                resampled_audio = resampled_audio / max_val * 0.7
            
            # Конвертируем обратно в int16
            resampled_int16 = (resampled_audio * 32767).astype(np.int16)
            
            return resampled_int16.tobytes()
            
        except Exception as e:
            print(f"Ошибка ресемплинга: {e}")
            return audio_data
    
    def detect_speech(self, audio_data):
        """Экстремально строгое определение речи с спектральным анализом для RTSP микрофона"""
        try:
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # RMS энергия
            rms = np.sqrt(np.mean(audio_float**2))
            
            # Обновляем адаптивный порог
            self.update_adaptive_threshold(rms)
            
            # Динамический диапазон
            if len(audio_float) > 100:
                dynamic_range = np.max(audio_float) - np.min(audio_float)
            else:
                dynamic_range = 0
            
            # ZCR (Zero Crossing Rate) для лучшего определения речи
            zcr = np.sum(np.diff(np.sign(audio_float)) != 0) / len(audio_float)
            
            # Дополнительные проверки на шумы
            signal_variance = np.var(audio_float)
            signal_skewness = np.mean((audio_float - np.mean(audio_float))**3) / (np.std(audio_float)**3)
            
            # Проверяем, что сигнал не является постоянным шумом
            is_noise = signal_variance < self.NOISE_FILTER_THRESHOLD
            
            # Проверяем, что сигнал не является импульсным шумом
            is_impulse_noise = abs(signal_skewness) > 2.0
            
            # Спектральный анализ
            spectral_features = self.analyze_spectral_features(audio_float)
            
            # Очень строгие условия для RTSP микрофона
            energy_condition = rms > self.adaptive_threshold  # Используем адаптивный порог
            dynamic_condition = dynamic_range > 0.03  # Еще больше увеличиваем порог
            zcr_condition = zcr > 0.04  # Еще больше увеличиваем порог ZCR
            not_noise_condition = not is_noise
            not_impulse_condition = not is_impulse_noise
            
            # Дополнительная проверка: энергия должна быть значительно выше фонового шума
            energy_above_background = rms > (self.adaptive_threshold * 2.0)  # Увеличиваем коэффициент
            
            # Спектральные условия для речи
            spectral_centroid_condition = (spectral_features['spectral_centroid'] > self.SPECTRAL_CENTROID_THRESHOLD and 
                                         spectral_features['spectral_centroid'] < 4000)
            spectral_rolloff_condition = spectral_features['spectral_rolloff'] > self.SPECTRAL_ROLLOFF_THRESHOLD
            speech_ratio_condition = spectral_features['speech_ratio'] > 0.3  # 30% энергии в речевом диапазоне
            
            # Все условия должны выполняться для определения речи
            return (energy_condition and dynamic_condition and zcr_condition and 
                   not_noise_condition and not_impulse_condition and energy_above_background and
                   spectral_centroid_condition and spectral_rolloff_condition and speech_ratio_condition)
            
        except Exception as e:
            print(f"Ошибка детекции речи: {e}")
            return False
    
    def detect_speech_end(self, audio_data):
        """Определяет окончание речи с адаптивными порогами"""
        try:
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # RMS энергия
            rms = np.sqrt(np.mean(audio_float**2))
            
            # Динамический диапазон
            if len(audio_float) > 100:
                dynamic_range = np.max(audio_float) - np.min(audio_float)
            else:
                dynamic_range = 0
            
            # ZCR (Zero Crossing Rate)
            zcr = np.sum(np.diff(np.sign(audio_float)) != 0) / len(audio_float)
            
            # Используем адаптивный порог для определения окончания речи
            adaptive_end_threshold = self.adaptive_threshold * 0.8  # 80% от адаптивного порога
            
            # Условия для определения окончания речи
            energy_condition = rms < adaptive_end_threshold
            dynamic_condition = dynamic_range < 0.01  # Более строгий порог
            zcr_condition = zcr < 0.02  # Более строгий порог ZCR
            
            # Речь заканчивается, если выполняются условия тишины
            return energy_condition and (dynamic_condition or zcr_condition)
            
        except Exception as e:
            print(f"Ошибка определения окончания речи: {e}")
            return False
    
    def process_audio_chunk(self, audio_chunk):
        """Обрабатывает кусок аудио с предварительной записью"""
        if not self.is_recording:
            return
            
        # Ресемплируем аудио
        resampled_audio = self.resample_audio(audio_chunk)
        
        # Всегда добавляем в предварительный буфер
        self.pre_record_buffer.append(resampled_audio)
        self.audio_buffer.append(resampled_audio)
        
        # Детекция речи
        is_speech = self.detect_speech(resampled_audio)
        
        if is_speech:
            if not self.speech_started:
                # Добавляем в буфер валидации
                self.speech_validation_buffer.append(resampled_audio)
                
                # Валидируем качество речи
                if len(self.speech_validation_buffer) >= 5:
                    validation_passed = 0
                    for validation_audio in self.speech_validation_buffer:
                        if self.validate_speech_quality(validation_audio):
                            validation_passed += 1
                    
                    # Требуем, чтобы большинство кадров прошли валидацию
                    if validation_passed >= 3:
                        self.speech_confirmation_count += 1
                    else:
                        self.speech_confirmation_count = 0
                        return
                else:
                    return
                
                # Требуем подтверждения речи в нескольких кадрах подряд
                if self.speech_confirmation_count >= self.SPEECH_CONFIRMATION_FRAMES:
                    self.speech_started = True
                    self.speech_frames = []
                    self.silence_frames = 0
                    self.speech_confirmation_count = 0
                    self.speech_start_time = time.time()  # Записываем время начала
                    print(f"🎤 Начало речи... (RTSP микрофон, порог: {self.adaptive_threshold:.4f}, валидация: {validation_passed}/5, макс. {self.MAX_RECORDING_LENGTH}с)")
                    
                    # Добавляем предварительно записанные кадры для захвата начала речи
                    for pre_frame in self.pre_record_buffer:
                        self.speech_frames.append(pre_frame)
                else:
                    # Пока не подтвердили речь, не записываем
                    return
            
            if self.speech_started:
                # Проверяем максимальную длину записи
                if self.speech_start_time is not None:
                    current_time = time.time()
                    recording_duration = current_time - self.speech_start_time
                    remaining_time = self.MAX_RECORDING_LENGTH - recording_duration
                    
                    # Показываем предупреждение за 5 секунд до окончания
                    if remaining_time <= 5.0 and remaining_time > 4.9:
                        print(f"⚠️ Осталось {remaining_time:.1f}с до окончания записи")
                    
                    if recording_duration >= self.MAX_RECORDING_LENGTH:
                        print(f"⏰ Максимальная длина записи достигнута ({self.MAX_RECORDING_LENGTH}с), завершаем...")
                        self.finish_speech()
                        return
                
                self.speech_frames.append(resampled_audio)
                self.silence_frames = 0
            
        else:
            # Сбрасываем счетчик подтверждения речи при отсутствии речи
            if not self.speech_started:
                self.speech_confirmation_count = 0
                self.speech_validation_buffer.clear()  # Очищаем буфер валидации
            
            if self.speech_started:
                # Используем отдельную функцию для определения окончания речи
                is_speech_end = self.detect_speech_end(resampled_audio)
                
                if is_speech_end:
                    self.silence_frames += 1
                else:
                    # Если это не тишина, продолжаем запись
                    self.speech_frames.append(resampled_audio)
                    self.silence_frames = 0
                    return
                
                silence_duration = self.silence_frames * self.CHUNK_SIZE / self.TARGET_SAMPLE_RATE
                if silence_duration >= self.MAX_SILENCE_GAP:
                    self.finish_speech()
    
    def finish_speech(self):
        """Завершает обработку речи"""
        if self.speech_started and not self.processing:
            self.speech_started = False
            self.processing = True
            self.speech_start_time = None  # Сбрасываем время начала
            
            speech_audio = b''.join(self.speech_frames)
            speech_duration = len(speech_audio) / (self.TARGET_SAMPLE_RATE * 2)  # 2 байта на сэмпл
            
            if speech_duration >= self.MIN_SPEECH_LENGTH:
                print(f"🔍 Обрабатываем речь RTSP ({speech_duration:.1f}с) с предварительной записью...")
                threading.Thread(target=self.process_audio, args=(speech_audio,), daemon=True).start()
            else:
                print(f"⏭️ Слишком короткая речь ({speech_duration:.1f}с < {self.MIN_SPEECH_LENGTH}с)")
                self.processing = False
    
    def process_audio(self, audio_data):
        """Обрабатывает аудио с помощью Whisper и Google с улучшенной обработкой"""
        try:
            # Применяем улучшенную обработку аудио
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # Удаляем DC компонент
            audio_float = audio_float - np.mean(audio_float)
            
            # Дополнительная фильтрация для улучшения качества русского языка
            if len(audio_float) > 1000:
                # Мягкое сглаживание для уменьшения шума
                from scipy.ndimage import uniform_filter1d
                audio_float = uniform_filter1d(audio_float, size=2)  # Уменьшили размер фильтра
                
                # Дополнительная фильтрация для русских согласных
                # Усиливаем высокие частоты для лучшего распознавания согласных
                if len(audio_float) > 100:
                    high_freq_boost = np.gradient(audio_float) * 0.03  # Уменьшили усиление
                    audio_float = audio_float + high_freq_boost
                
                # Дополнительная обработка для улучшения распознавания русского языка
                # Применяем предварительный фильтр для речевого диапазона
                from scipy import signal
                nyquist = self.TARGET_SAMPLE_RATE / 2
                low = 300 / nyquist  # Стандартный речевой диапазон
                high = 3400 / nyquist  # Стандартный речевой диапазон
                b, a = signal.butter(2, [low, high], btype='band')  # Уменьшили порядок фильтра
                audio_float = signal.filtfilt(b, a, audio_float)
            
            # Дополнительная обработка аудио для улучшения распознавания русского языка
            # Применяем предварительный фильтр для речевого диапазона
            from scipy import signal
            nyquist = self.TARGET_SAMPLE_RATE / 2
            low = 150 / nyquist  # Еще больше расширяем низкие частоты для русских гласных
            high = 4500 / nyquist  # Еще больше расширяем высокие частоты для русских согласных
            b, a = signal.butter(6, [low, high], btype='band')  # Увеличиваем порядок фильтра
            audio_float = signal.filtfilt(b, a, audio_float)
            
            # Дополнительная нормализация для улучшения качества
            if np.max(np.abs(audio_float)) > 0:
                audio_float = audio_float / np.max(np.abs(audio_float)) * 0.9  # Увеличиваем громкость
            
            results = []
            
            def whisper_work():
                try:
                    # Проверяем валидность аудио данных
                    if len(audio_float) == 0 or np.all(audio_float == 0):
                        results.append("❌ WHISPER: Пустое аудио")
                        return
                    
                    # Убеждаемся, что аудио имеет правильный тип данных
                    audio_for_whisper = audio_float.astype(np.float32)
                    
                    # Первая попытка с агрессивными настройками для русского языка
                    result = self.whisper_model.transcribe(
                        audio_for_whisper,
                        language="ru",  # Принудительно только русский язык
                        fp16=False,
                        verbose=False,
                        temperature=0.0,
                        word_timestamps=False,
                        initial_prompt="Русская речь. Говорю на русском языке. Только русские слова",
                        condition_on_previous_text=False,
                        compression_ratio_threshold=2.4,
                        logprob_threshold=-1.0,
                        no_speech_threshold=0.6,
                        best_of=10,  # Максимум вариантов для лучшего качества
                        beam_size=20,  # Максимальный размер луча
                        patience=3.0,  # Максимум терпения
                        length_penalty=0.3,  # Минимальный штраф за длину
                        suppress_tokens=[-1],
                        without_timestamps=True,
                        suppress_blank=True  # Подавляем пустые токены
                    )
                    
                    # Проверяем, что Whisper определил русский язык
                    detected_language = result.get("language", "unknown")
                    
                    # Если определил английский, делаем повторную попытку с максимально агрессивными настройками
                    if detected_language == "en" or detected_language == "english":
                        try:
                            result = self.whisper_model.transcribe(
                                audio_for_whisper,
                                language="ru",
                                fp16=False,
                                verbose=False,
                                temperature=0.0,
                                word_timestamps=False,
                                initial_prompt="Русский язык. Русская речь. Только русские слова. Никакого английского языка. Говорю по-русски.",
                                condition_on_previous_text=False,
                                compression_ratio_threshold=2.4,
                                logprob_threshold=-1.0,
                                no_speech_threshold=0.6,
                                best_of=20,  # Максимум вариантов
                                beam_size=50,  # Максимальный размер луча
                                patience=5.0,  # Максимум терпения
                                length_penalty=0.1,  # Минимальный штраф за длину
                                suppress_tokens=[-1],
                                without_timestamps=True,
                                suppress_blank=True
                            )
                        except Exception as e:
                            # Если повторная попытка не удалась, используем первый результат
                            pass
                    
                    text = result["text"].strip()
                    if text and len(text) > 1:
                        # Проверяем, что результат на русском языке
                        detected_language = result.get("language", "unknown")
                        
                        # Фильтруем результат - оставляем только русские символы
                        text_filtered = self.filter_russian_only(text)
                        
                        if text_filtered and len(text_filtered) > 1:
                            results.append(f"🎯 WHISPER (RU): {text_filtered}")
                            # Показываем предупреждение, если Whisper определил неправильный язык
                            if detected_language != "ru":
                                results.append(f"⚠️ Whisper определил язык как: {detected_language}, но принудительно русский")
                        else:
                            results.append("❌ WHISPER: Нет русских слов в результате")
                    else:
                        results.append("❌ WHISPER: Пустой результат")
                except Exception as e:
                    results.append(f"❌ WHISPER: {e}")
            
            def google_work():
                try:
                    # Проверяем валидность аудио данных
                    if len(audio_data) == 0:
                        results.append("❌ GOOGLE: Пустое аудио")
                        return
                    
                    # Создаем улучшенное аудио для Google
                    # Добавляем паузы в начале и конце для лучшего распознавания
                    silence_padding_start = np.zeros(int(self.TARGET_SAMPLE_RATE * 0.1), dtype=np.int16)  # 0.1 секунды в начале
                    silence_padding_end = np.zeros(int(self.TARGET_SAMPLE_RATE * 0.3), dtype=np.int16)    # 0.3 секунды в конце
                    audio_np = np.frombuffer(audio_data, dtype=np.int16)
                    enhanced_audio = np.concatenate([silence_padding_start, audio_np, silence_padding_end])
                    
                    # Конвертируем в формат для Google
                    audio_data_google = sr.AudioData(
                        enhanced_audio.tobytes(), 
                        self.TARGET_SAMPLE_RATE, 
                        2
                    )
                    
                    # Только русский язык
                    languages = [
                        ('ru-RU', 'RU'),
                        ('ru', 'RU_ALT')
                    ]
                    
                    for lang_code, lang_name in languages:
                        try:
                            if lang_code:
                                text = self.google_recognizer.recognize_google(
                                    audio_data_google, 
                                    language=lang_code,
                                    show_all=False
                                )
                            else:
                                text = self.google_recognizer.recognize_google(
                                    audio_data_google,
                                    show_all=False
                                )
                            
                            if text and len(text) > 1:
                                # Фильтруем результат Google - оставляем только русские символы
                                text_filtered = self.filter_russian_only(text)
                                
                                if text_filtered and len(text_filtered) > 1:
                                    results.append(f"🌐 GOOGLE [{lang_name}]: {text_filtered}")
                                    return
                                else:
                                    # Если нет русских слов, пробуем следующий язык
                                    continue
                        except sr.UnknownValueError:
                            continue
                        except sr.RequestError as e:
                            results.append(f"❌ GOOGLE: Ошибка сервера - {e}")
                            return
                        except Exception as e:
                            continue
                    
                    results.append("❌ GOOGLE: Нет русских слов в результате")
                        
                except Exception as e:
                    results.append(f"❌ GOOGLE: {e}")
            
            # Запускаем потоки
            whisper_thread = threading.Thread(target=whisper_work)
            google_thread = threading.Thread(target=google_work)
            
            whisper_thread.start()
            google_thread.start()
            
            whisper_thread.join(timeout=3)
            google_thread.join(timeout=3)
            
            # Выводим результаты
            for result in results:
                print(result)
            print("-" * 40)
            
        except Exception as e:
            print(f"❌ Ошибка: {e}")
        finally:
            self.processing = False
    
    def start_recording(self):
        """Начинает запись с кастомного микрофона"""
        if not self.rtsp_recorder.start_recording():
            print("❌ Не удалось подключиться к кастомному микрофону")
            return False
            
        self.is_recording = True
        
        # Запускаем поток обработки аудио
        self.audio_processing_thread = threading.Thread(target=self.audio_processing_loop)
        self.audio_processing_thread.daemon = True
        self.audio_processing_thread.start()
        
        print("🎤 Запись начата. Говорите полными предложениями...")
        return True
    
    def audio_processing_loop(self):
        """Основной цикл обработки аудио"""
        chunk_size = self.CHUNK_SIZE * self.SAMPLE_WIDTH  # Размер куска в байтах
        
        while self.is_recording:
            try:
                # Получаем кусок аудио от RTSP
                audio_chunk = self.rtsp_recorder.get_audio_chunk(chunk_size)
                
                if audio_chunk:
                    self.process_audio_chunk(audio_chunk)
                else:
                    time.sleep(0.01)  # Небольшая пауза если нет данных
                    
            except Exception as e:
                print(f"Ошибка в цикле обработки аудио: {e}")
                time.sleep(0.1)
    
    def stop_recording(self):
        """Останавливает запись"""
        self.is_recording = False
        
        if self.speech_started:
            self.finish_speech()
        
        self.rtsp_recorder.stop_recording()
        print("⏹️ Запись остановлена")
    
    def run(self):
        """Основной цикл программы"""
        print("🚀 Запуск интегрированного STT с кастомным микрофоном...")
        print("Нажмите Ctrl+C для выхода")
        print("-" * 50)
        
        try:
            if not self.start_recording():
                return
                
            while True:
                time.sleep(0.1)
                
        except KeyboardInterrupt:
            print("\n🛑 Остановка...")
        finally:
            self.stop_recording()
            print("👋 Программа завершена")


def main():
    """Главная функция"""
    print("🎤 Интегрированный Speech-to-Text с кастомным микрофоном")
    print("=" * 60)
    
    # Настройки кастомного микрофона
    RTSP_HOST = "192.168.1.197"
    RTSP_USERNAME = "igsound"
    RTSP_PASSWORD = "igsound"
    
    stt = IntegratedSTT(
        whisper_model_size="base",
        rtsp_host=RTSP_HOST,
        rtsp_username=RTSP_USERNAME,
        rtsp_password=RTSP_PASSWORD
    )
    stt.run()


if __name__ == "__main__":
    main()
