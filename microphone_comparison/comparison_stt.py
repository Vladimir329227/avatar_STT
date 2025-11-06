import whisper
import speech_recognition as sr
import pyaudio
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
import queue

class RTSPAudioRecorder:
    """Класс для получения аудио с кастомного микрофона через RTSP (без лишних логов)"""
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
            except:
                pass
        
        self.cleanup()
    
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


class RegularMicrophone:
    """Класс для работы с обычным микрофоном"""
    def __init__(self):
        self.audio = pyaudio.PyAudio()
        self.CHUNK = 1024
        self.FORMAT = pyaudio.paInt16
        self.CHANNELS = 1
        self.RATE = 16000
        self.stream = None
        self.audio_queue = queue.Queue()
        self.recording = False
        
    def audio_callback(self, in_data, frame_count, time_info, status):
        """Callback для получения аудио с обычного микрофона"""
        if self.recording:
            self.audio_queue.put(in_data)
        return (in_data, pyaudio.paContinue)
    
    def start_recording(self):
        """Начинает запись с обычного микрофона"""
        try:
            self.stream = self.audio.open(
                format=self.FORMAT,
                channels=self.CHANNELS,
                rate=self.RATE,
                input=True,
                frames_per_buffer=self.CHUNK,
                stream_callback=self.audio_callback
            )
            self.stream.start_stream()
            self.recording = True
            return True
        except Exception as e:
            return False
    
    def stop_recording(self):
        """Останавливает запись"""
        self.recording = False
        if self.stream:
            self.stream.stop_stream()
            self.stream.close()
    
    def get_audio_chunk(self):
        """Получает кусок аудио данных"""
        try:
            return self.audio_queue.get_nowait()
        except queue.Empty:
            return None
    
    def cleanup(self):
        """Очистка ресурсов"""
        self.recording = False
        if self.stream:
            self.stream.stop_stream()
            self.stream.close()
        self.audio.terminate()


class ComparisonSTT:
    """Класс для сравнения качества распознавания между микрофонами"""
    def __init__(self, whisper_model_size="base", rtsp_host="192.168.1.197", 
                 rtsp_username="igsound", rtsp_password="igsound"):
        """Инициализация системы сравнения"""
        print("🔄 Инициализация системы сравнения микрофонов...")
        
        # Whisper
        print("📥 Загружаем Whisper...")
        self.whisper_model = whisper.load_model(whisper_model_size)
        print("✅ Whisper готов")
        
        # Google
        print("📥 Настраиваем Google...")
        self.google_recognizer = sr.Recognizer()
        print("✅ Google готов")
        
        # Микрофоны
        print("📥 Настраиваем микрофоны...")
        self.rtsp_recorder = RTSPAudioRecorder(
            host=rtsp_host,
            username=rtsp_username,
            password=rtsp_password
        )
        self.regular_mic = RegularMicrophone()
        print("✅ Микрофоны готовы")
        
        # Настройки
        self.RTSP_SAMPLE_RATE = 24000
        self.TARGET_SAMPLE_RATE = 16000
        self.CHUNK_SIZE = 1024
        self.CHANNELS = 1
        self.SAMPLE_WIDTH = 2
        
        # Настройки для детекции речи
        self.SILENCE_THRESHOLD = 0.01
        self.MIN_SPEECH_LENGTH = 1.0
        self.MAX_SILENCE_GAP = 1.5
        self.BUFFER_SIZE = 20
        
        self.setup_filters()
        
        # Состояние
        self.is_recording = False
        self.rtsp_buffer = deque(maxlen=int(self.RTSP_SAMPLE_RATE * self.BUFFER_SIZE / self.CHUNK_SIZE))
        self.regular_buffer = deque(maxlen=int(self.TARGET_SAMPLE_RATE * self.BUFFER_SIZE / self.CHUNK_SIZE))
        
        # Состояние речи
        self.rtsp_speech_started = False
        self.rtsp_speech_frames = []
        self.rtsp_silence_frames = 0
        
        self.regular_speech_started = False
        self.regular_speech_frames = []
        self.regular_silence_frames = 0
        
        self.processing = False
        
        print("🚀 Система сравнения готова!")
        print("=" * 50)
    
    def setup_filters(self):
        """Настройка фильтров для конвертации частоты дискретизации"""
        nyquist_original = self.RTSP_SAMPLE_RATE / 2
        
        # Полосовой фильтр для речевого диапазона
        low = 300 / nyquist_original
        high = 3400 / nyquist_original
        self.b, self.a = signal.butter(4, [low, high], btype='band')
        
        # Коэффициент децимации
        self.decimation_factor = self.RTSP_SAMPLE_RATE // self.TARGET_SAMPLE_RATE
    
    def resample_audio(self, audio_data):
        """Конвертирует аудио с 24000 Гц на 16000 Гц"""
        try:
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # Применяем полосовой фильтр
            filtered_audio = signal.filtfilt(self.b, self.a, audio_float.astype(np.float64)).astype(np.float32)
            
            # Децимация
            resampled_audio = filtered_audio[::self.decimation_factor]
            
            # Конвертируем обратно в int16
            resampled_int16 = (resampled_audio * 32767).astype(np.int16)
            
            return resampled_int16.tobytes()
            
        except Exception as e:
            return audio_data
    
    def detect_speech(self, audio_data, sample_rate):
        """Определяет речь в аудиоданных"""
        try:
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            rms = np.sqrt(np.mean(audio_float**2))
            
            if len(audio_float) > 100:
                dynamic_range = np.max(audio_float) - np.min(audio_float)
                return rms > self.SILENCE_THRESHOLD and dynamic_range > 0.01
            
            return rms > self.SILENCE_THRESHOLD
            
        except Exception as e:
            return False
    
    def process_audio_chunk(self, audio_chunk, is_rtsp=True):
        """Обрабатывает кусок аудио"""
        if not self.is_recording:
            return
            
        if is_rtsp:
            # Ресемплируем аудио для RTSP
            resampled_audio = self.resample_audio(audio_chunk)
            self.rtsp_buffer.append(resampled_audio)
            is_speech = self.detect_speech(resampled_audio, self.TARGET_SAMPLE_RATE)
            
            if is_speech:
                if not self.rtsp_speech_started:
                    self.rtsp_speech_started = True
                    self.rtsp_speech_frames = []
                    self.rtsp_silence_frames = 0
                    print("🎤 [КАСТОМНЫЙ] Начало речи...")
                
                self.rtsp_speech_frames.append(resampled_audio)
                self.rtsp_silence_frames = 0
                
            else:
                if self.rtsp_speech_started:
                    self.rtsp_silence_frames += 1
                    
                    silence_duration = self.rtsp_silence_frames * self.CHUNK_SIZE / self.TARGET_SAMPLE_RATE
                    if silence_duration >= self.MAX_SILENCE_GAP:
                        self.finish_speech("КАСТОМНЫЙ", self.rtsp_speech_frames)
                        self.rtsp_speech_started = False
                        self.rtsp_speech_frames = []
                        self.rtsp_silence_frames = 0
        else:
            # Обычный микрофон
            self.regular_buffer.append(audio_chunk)
            is_speech = self.detect_speech(audio_chunk, self.TARGET_SAMPLE_RATE)
            
            if is_speech:
                if not self.regular_speech_started:
                    self.regular_speech_started = True
                    self.regular_speech_frames = []
                    self.regular_silence_frames = 0
                    print("🎤 [ОБЫЧНЫЙ] Начало речи...")
                
                self.regular_speech_frames.append(audio_chunk)
                self.regular_silence_frames = 0
                
            else:
                if self.regular_speech_started:
                    self.regular_silence_frames += 1
                    
                    silence_duration = self.regular_silence_frames * self.CHUNK_SIZE / self.TARGET_SAMPLE_RATE
                    if silence_duration >= self.MAX_SILENCE_GAP:
                        self.finish_speech("ОБЫЧНЫЙ", self.regular_speech_frames)
                        self.regular_speech_started = False
                        self.regular_speech_frames = []
                        self.regular_silence_frames = 0
    
    def finish_speech(self, mic_type, speech_frames):
        """Завершает обработку речи"""
        if not self.processing:
            self.processing = True
            
            speech_audio = b''.join(speech_frames)
            speech_duration = len(speech_audio) / (self.TARGET_SAMPLE_RATE * 2)
            
            if speech_duration >= self.MIN_SPEECH_LENGTH:
                print(f"🔍 [{mic_type}] Обрабатываем речь ({speech_duration:.1f}с)...")
                threading.Thread(target=self.process_audio, args=(speech_audio, mic_type), daemon=True).start()
            else:
                print(f"⏭️ [{mic_type}] Слишком короткая речь")
                self.processing = False
    
    def process_audio(self, audio_data, mic_type):
        """Обрабатывает аудио с помощью Whisper и Google"""
        try:
            # Применяем дополнительные фильтры
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # Нормализация
            if np.max(np.abs(audio_float)) > 0:
                audio_float = audio_float / np.max(np.abs(audio_float)) * 0.8
            
            results = []
            
            def whisper_work():
                try:
                    result = self.whisper_model.transcribe(
                        audio_float,
                        language=None,
                        fp16=False,
                        verbose=False,
                        temperature=0.0
                    )
                    
                    text = result["text"].strip()
                    if text and len(text) > 1:
                        results.append(f"🎯 WHISPER: {text}")
                except Exception as e:
                    results.append(f"❌ WHISPER: {e}")
            
            def google_work():
                try:
                    # Создаем аудио для Google
                    silence_padding = np.zeros(int(self.TARGET_SAMPLE_RATE * 0.2), dtype=np.int16)
                    audio_np = np.frombuffer(audio_data, dtype=np.int16)
                    enhanced_audio = np.concatenate([audio_np, silence_padding])
                    
                    # Конвертируем в формат для Google
                    audio_data_google = sr.AudioData(
                        enhanced_audio.tobytes(), 
                        self.TARGET_SAMPLE_RATE, 
                        2
                    )
                    
                    # Пробуем разные языки
                    languages = [
                        ('ru-RU', 'RU'),
                        ('en-US', 'EN'),
                        (None, 'AUTO')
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
                                results.append(f"🌐 GOOGLE: [{lang_name}] {text}")
                                return
                        except sr.UnknownValueError:
                            continue
                        except sr.RequestError as e:
                            results.append(f"❌ GOOGLE: Ошибка сервера - {e}")
                            return
                        except Exception as e:
                            continue
                    
                    results.append("❌ GOOGLE: Не распознано")
                        
                except Exception as e:
                    results.append(f"❌ GOOGLE: {e}")
            
            # Запускаем потоки
            whisper_thread = threading.Thread(target=whisper_work)
            google_thread = threading.Thread(target=google_work)
            
            whisper_thread.start()
            google_thread.start()
            
            whisper_thread.join(timeout=3)
            google_thread.join(timeout=3)
            
            # Выводим результаты с указанием типа микрофона
            print(f"\n📊 РЕЗУЛЬТАТЫ [{mic_type} МИКРОФОН]:")
            for result in results:
                print(f"  {result}")
            print("-" * 50)
            
        except Exception as e:
            print(f"❌ [{mic_type}] Ошибка: {e}")
        finally:
            self.processing = False
    
    def start_recording(self):
        """Начинает запись с обоих микрофонов"""
        print("🎤 Запуск записи с обоих микрофонов...")
        
        # Запускаем кастомный микрофон
        if not self.rtsp_recorder.start_recording():
            print("❌ Не удалось подключиться к кастомному микрофону")
            return False
        
        # Запускаем обычный микрофон
        if not self.regular_mic.start_recording():
            print("❌ Не удалось запустить обычный микрофон")
            self.rtsp_recorder.stop_recording()
            return False
        
        self.is_recording = True
        
        # Запускаем потоки обработки аудио
        self.rtsp_thread = threading.Thread(target=self.rtsp_processing_loop)
        self.regular_thread = threading.Thread(target=self.regular_processing_loop)
        
        self.rtsp_thread.daemon = True
        self.regular_thread.daemon = True
        
        self.rtsp_thread.start()
        self.regular_thread.start()
        
        print("✅ Запись начата с обоих микрофонов")
        print("Говорите полными предложениями...")
        return True
    
    def rtsp_processing_loop(self):
        """Цикл обработки аудио с кастомного микрофона"""
        chunk_size = self.CHUNK_SIZE * self.SAMPLE_WIDTH
        
        while self.is_recording:
            try:
                audio_chunk = self.rtsp_recorder.get_audio_chunk(chunk_size)
                if audio_chunk:
                    self.process_audio_chunk(audio_chunk, is_rtsp=True)
                else:
                    time.sleep(0.01)
            except Exception as e:
                time.sleep(0.1)
    
    def regular_processing_loop(self):
        """Цикл обработки аудио с обычного микрофона"""
        while self.is_recording:
            try:
                audio_chunk = self.regular_mic.get_audio_chunk()
                if audio_chunk:
                    self.process_audio_chunk(audio_chunk, is_rtsp=False)
                else:
                    time.sleep(0.01)
            except Exception as e:
                time.sleep(0.1)
    
    def stop_recording(self):
        """Останавливает запись"""
        self.is_recording = False
        
        # Завершаем речь если она началась
        if self.rtsp_speech_started:
            self.finish_speech("КАСТОМНЫЙ", self.rtsp_speech_frames)
        if self.regular_speech_started:
            self.finish_speech("ОБЫЧНЫЙ", self.regular_speech_frames)
        
        self.rtsp_recorder.stop_recording()
        self.regular_mic.stop_recording()
        
        print("⏹️ Запись остановлена")
    
    def run(self):
        """Основной цикл программы"""
        print("🚀 Запуск сравнения микрофонов...")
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
            self.rtsp_recorder.cleanup()
            self.regular_mic.cleanup()
            print("👋 Программа завершена")


def main():
    """Главная функция"""
    print("🎤 Сравнение качества распознавания микрофонов")
    print("=" * 60)
    
    # Настройки кастомного микрофона
    RTSP_HOST = "192.168.1.197"
    RTSP_USERNAME = "igsound"
    RTSP_PASSWORD = "igsound"
    
    stt = ComparisonSTT(
        whisper_model_size="base",
        rtsp_host=RTSP_HOST,
        rtsp_username=RTSP_USERNAME,
        rtsp_password=RTSP_PASSWORD
    )
    stt.run()


if __name__ == "__main__":
    main()

