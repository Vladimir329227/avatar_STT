#!/usr/bin/env python3
"""
Скрипт для тестирования подключения к кастомному микрофону
"""

import sys
import time
from integrated_stt import RTSPAudioRecorder

def test_rtsp_connection():
    """Тестирует подключение к RTSP микрофону"""
    print("🔍 Тестирование подключения к кастомному микрофону...")
    print("=" * 50)
    
    # Настройки подключения
    HOST = "192.168.1.197"
    USERNAME = "igsound"
    PASSWORD = "igsound"
    
    try:
        # Создаем рекордер
        recorder = RTSPAudioRecorder(
            host=HOST,
            username=USERNAME,
            password=PASSWORD
        )
        
        print(f"📡 Подключение к {HOST}...")
        
        # Тестируем подключение
        if recorder.start_rtsp_connection():
            print("✅ RTSP подключение успешно!")
            
            # Тестируем запись в течение 5 секунд
            print("🎤 Тестируем запись аудио (5 секунд)...")
            recorder.start_recording()
            
            start_time = time.time()
            while time.time() - start_time < 5:
                time.sleep(0.1)
                if len(recorder.audio_buffer) > 0:
                    print(f"📊 Получено данных: {len(recorder.audio_buffer)} байт")
            
            recorder.stop_recording()
            
            if len(recorder.audio_buffer) > 0:
                print(f"✅ Успешно получено {len(recorder.audio_buffer)} байт аудио данных")
                print("🎉 Кастомный микрофон работает корректно!")
                return True
            else:
                print("❌ Аудио данные не получены")
                return False
        else:
            print("❌ Не удалось подключиться к RTSP серверу")
            return False
            
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        return False

def main():
    """Главная функция тестирования"""
    print("🎤 Тестер подключения к кастомному микрофону")
    print("=" * 50)
    
    success = test_rtsp_connection()
    
    if success:
        print("\n✅ Тест пройден успешно!")
        print("Теперь можно запускать integrated_stt.py")
    else:
        print("\n❌ Тест не пройден!")
        print("Проверьте настройки подключения к микрофону")
        sys.exit(1)

if __name__ == "__main__":
    main()

