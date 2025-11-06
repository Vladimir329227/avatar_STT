import whisper
import speech_recognition as sr
import pyaudio
import numpy as np
import threading
import time
from scipy import signal
from collections import deque

class ImprovedSTT:
    def __init__(self, whisper_model_size="base"):
        """Улучшенный STT с исправлением Google"""
        print("🔄 Инициализация улучшенного STT...")
        
        # Whisper
        print("📥 Загружаем Whisper...")
        self.whisper_model = whisper.load_model(whisper_model_size)
        print("✅ Whisper готов")
        
        # Google
        print("📥 Настраиваем Google...")
        self.google_recognizer = sr.Recognizer()
        self.google_microphone = sr.Microphone()
        
        with self.google_microphone as source:
            self.google_recognizer.adjust_for_ambient_noise(source, duration=0.5)
        print("✅ Google готов")
        
        # Настройки
        self.CHUNK = 1024
        self.FORMAT = pyaudio.paInt16
        self.CHANNELS = 1
        self.RATE = 16000
        
        # Улучшенные настройки для русского языка
        self.SILENCE_THRESHOLD = 0.005  # Снижаем порог для лучшего захвата начала речи
        self.MIN_SPEECH_LENGTH = 0.5  # Уменьшаем минимальную длину речи
        self.MAX_SILENCE_GAP = 2.0  # Увеличиваем паузу для завершения речи
        self.BUFFER_SIZE = 30  # Увеличиваем буфер для предварительной записи
        self.PRE_RECORD_BUFFER = 15  # Количество кадров для предварительной записи (увеличиваем)
        
        self.audio = pyaudio.PyAudio()
        self.setup_filters()
        
        # Состояние
        self.is_recording = False
        self.audio_buffer = deque(maxlen=int(self.RATE * self.BUFFER_SIZE / self.CHUNK))
        self.pre_record_buffer = deque(maxlen=self.PRE_RECORD_BUFFER)  # Буфер для предварительной записи
        self.speech_started = False
        self.speech_frames = []
        self.silence_frames = 0
        self.processing = False
        
        print("🚀 Улучшенный STT готов!")
        print("=" * 50)
        
    def setup_filters(self):
        """Настройка фильтров для русского языка"""
        nyquist = self.RATE / 2
        # Оптимизируем частотный диапазон для русского языка
        low = 200 / nyquist  # Расширяем низкие частоты
        high = 4000 / nyquist  # Расширяем высокие частоты для русских согласных
        self.b, self.a = signal.butter(4, [low, high], btype='band')
        # Убеждаемся, что коэффициенты имеют правильный тип данных
        self.b = self.b.astype(np.float32)
        self.a = self.a.astype(np.float32)
        
    def detect_speech(self, audio_data):
        """Улучшенное определение речи для русского языка"""
        audio_np = np.frombuffer(audio_data, dtype=np.int16)
        audio_float = audio_np.astype(np.float32) / 32768.0
        
        # RMS энергия
        rms = np.sqrt(np.mean(audio_float**2))
        
        # Динамический диапазон
        if len(audio_float) > 100:
            dynamic_range = np.max(audio_float) - np.min(audio_float)
        else:
            dynamic_range = 0
        
        # ZCR (Zero Crossing Rate) для лучшего определения речи
        zcr = np.sum(np.diff(np.sign(audio_float)) != 0) / len(audio_float)
        
        # Комбинированное условие для определения речи
        energy_condition = rms > self.SILENCE_THRESHOLD
        dynamic_condition = dynamic_range > 0.005  # Снижаем порог
        zcr_condition = zcr > 0.01  # ZCR для речи обычно выше
        
        return energy_condition and (dynamic_condition or zcr_condition)
    
    def audio_callback(self, in_data, frame_count, time_info, status):
        """Улучшенный callback с предварительной записью"""
        if self.is_recording:
            # Всегда добавляем в предварительный буфер
            self.pre_record_buffer.append(in_data)
            self.audio_buffer.append(in_data)
            
            is_speech = self.detect_speech(in_data)
            
            if is_speech:
                if not self.speech_started:
                    self.speech_started = True
                    self.speech_frames = []
                    self.silence_frames = 0
                    print("🎤 Начало речи... (включаем предварительную запись)")
                    
                    # Добавляем предварительно записанные кадры для захвата начала речи
                    for pre_frame in self.pre_record_buffer:
                        self.speech_frames.append(pre_frame)
                
                self.speech_frames.append(in_data)
                self.silence_frames = 0
                
            else:
                if self.speech_started:
                    self.silence_frames += 1
                    
                    silence_duration = self.silence_frames * self.CHUNK / self.RATE
                    if silence_duration >= self.MAX_SILENCE_GAP:
                        self.finish_speech()
                        
        return (in_data, pyaudio.paContinue)
    
    def finish_speech(self):
        """Завершает речь с улучшенной логикой"""
        if self.speech_started and not self.processing:
            self.speech_started = False
            self.processing = True
            
            speech_audio = b''.join(self.speech_frames)
            speech_duration = len(speech_audio) / self.RATE
            
            if speech_duration >= self.MIN_SPEECH_LENGTH:
                print(f"🔍 Обрабатываем речь ({speech_duration:.1f}с) с предварительной записью...")
                threading.Thread(target=self.process_audio, args=(speech_audio,), daemon=True).start()
            else:
                print(f"⏭️ Слишком короткая речь ({speech_duration:.1f}с < {self.MIN_SPEECH_LENGTH}с)")
                self.processing = False
    
    def process_audio(self, audio_data):
        """Обрабатывает аудио с улучшенной логикой для Google"""
        try:
            # Применяем улучшенную обработку аудио
            audio_np = np.frombuffer(audio_data, dtype=np.int16)
            audio_float = audio_np.astype(np.float32) / 32768.0
            
            # Удаляем DC компонент
            audio_float = audio_float - np.mean(audio_float)
            
            # Применяем полосовой фильтр (исправляем проблему с типами данных)
            filtered_audio = signal.filtfilt(self.b, self.a, audio_float).astype(np.float32)
            
            # Применяем оконную функцию для уменьшения артефактов
            window = signal.windows.hann(len(filtered_audio))
            filtered_audio = filtered_audio * window
            
            # Улучшенная нормализация
            if np.max(np.abs(filtered_audio)) > 0:
                # Используем более мягкую нормализацию
                max_val = np.max(np.abs(filtered_audio))
                filtered_audio = filtered_audio / max_val * 0.7
                
            # Добавляем небольшое усиление высоких частот для лучшего распознавания согласных
            if len(filtered_audio) > 1000:
                try:
                    # Простое усиление высоких частот
                    high_freq_boost = np.gradient(filtered_audio) * 0.1
                    filtered_audio = filtered_audio + high_freq_boost
                except Exception:
                    # Если не удается применить усиление, продолжаем без него
                    pass
            
            results = []
            
            def whisper_work():
                try:
                    # Проверяем валидность аудио данных
                    if len(filtered_audio) == 0 or np.all(filtered_audio == 0):
                        results.append("❌ WHISPER: Пустое аудио")
                        return
                    
                    # Убеждаемся, что аудио имеет правильный тип данных
                    audio_for_whisper = filtered_audio.astype(np.float32)
                    
                    result = self.whisper_model.transcribe(
                        audio_for_whisper,
                        language="ru",  # Указываем русский язык
                        fp16=False,
                        verbose=False,
                        temperature=0.0,
                        word_timestamps=True  # Включаем временные метки слов
                    )
                    
                    text = result["text"].strip()
                    if text and len(text) > 1:
                        results.append(f"🎯 WHISPER: {text}")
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
                    silence_padding_start = np.zeros(int(self.RATE * 0.1), dtype=np.int16)  # 0.1 секунды в начале
                    silence_padding_end = np.zeros(int(self.RATE * 0.3), dtype=np.int16)    # 0.3 секунды в конце
                    audio_np = np.frombuffer(audio_data, dtype=np.int16)
                    enhanced_audio = np.concatenate([silence_padding_start, audio_np, silence_padding_end])
                    
                    # Конвертируем в формат для Google
                    audio_data_google = sr.AudioData(
                        enhanced_audio.tobytes(), 
                        self.RATE, 
                        2
                    )
                    
                    # Приоритет русскому языку
                    languages = [
                        ('ru-RU', 'RU'),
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
            
            # Выводим результаты
            for result in results:
                print(result)
            print("-" * 40)
            
        except Exception as e:
            print(f"❌ Ошибка: {e}")
        finally:
            self.processing = False
    
    def start_recording(self):
        """Начинает запись"""
        self.is_recording = True
        
        self.stream = self.audio.open(
            format=self.FORMAT,
            channels=self.CHANNELS,
            rate=self.RATE,
            input=True,
            frames_per_buffer=self.CHUNK,
            stream_callback=self.audio_callback
        )
        
        self.stream.start_stream()
        print("🎤 Запись начата. Говорите полными предложениями...")
    
    def stop_recording(self):
        """Останавливает запись"""
        self.is_recording = False
        
        if self.speech_started:
            self.finish_speech()
        
        if hasattr(self, 'stream'):
            self.stream.stop_stream()
            self.stream.close()
        print("⏹️ Запись остановлена")
    
    def run(self):
        """Основной цикл"""
        print("🚀 Запуск улучшенного STT...")
        print("Нажмите Ctrl+C для выхода")
        print("-" * 50)
        
        try:
            self.start_recording()
            
            while True:
                time.sleep(0.1)
                
        except KeyboardInterrupt:
            print("\n🛑 Остановка...")
        finally:
            self.stop_recording()
            self.audio.terminate()
            print("👋 Программа завершена")

def main():
    """Главная функция"""
    print("🎤 Улучшенный Speech-to-Text (исправлен Google)")
    print("=" * 50)
    
    try:
        audio = pyaudio.PyAudio()
        device_count = audio.get_device_count()
        audio.terminate()
        
        if device_count == 0:
            print("❌ Микрофон не найден!")
            return
            
    except Exception as e:
        print(f"❌ Ошибка микрофона: {e}")
        return
    
    stt = ImprovedSTT(whisper_model_size="base")
    stt.run()

if __name__ == "__main__":
    main()
