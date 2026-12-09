from setuptools import find_packages, setup

package_name = 'voice_io_pkg'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='friend',
    maintainer_email='jinilkumar.patel@iitgn.ac.in',
    description='Shared voice input/output (microphone, STT, TTS) for the '
                'semantic mapping and LLM navigation nodes',
    license='TODO: License declaration',
    extras_require={
        'test': [
            'pytest',
        ],
    },
    entry_points={
        'console_scripts': [],
    },
)
