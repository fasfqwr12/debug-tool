#include "runthread.h"
#include <QThread>
#include <QTcpSocket>
#include <windows.h>
#include <QDebug>
#include "crc.h"
#include <QThreadPool>
#include <QRunnable>
#include <QMutex>
#include <QtConcurrent/QtConcurrent>
#include <QThreadPool>

runThread::runThread(QObject *parent) : QObject(parent)
{
    connect(this,SIGNAL(sigTask()),this,SLOT(slotRunTask()));
    connect(this,SIGNAL(sigTCPConnection()),this,SLOT(slotTCPConnection()));
    connect(this,SIGNAL(sigSerialPortJudgmentQualified()),this,SLOT(slotSerialPortJudgmentQualified()));
}

void runThread::slotTransferIp(QString a1,QString a2,QString a3){
    IpList = {a1,a2,a3};
}

void runThread::slotTransferPost(QString a1,QString a2,QString a3){
    PostList = {a1,a2,a3};
}

//连接TCP串口
void runThread::slotTCPConnection(){
    ConnectMachineNumber = {};
    ConnectMachineTCP = {};
    ConnectSocketDescriptor = {};
    for(int i = 0; i < IpList.size(); i++)
    {
        socket = new QTcpSocket();
        socket->connectToHost(IpList[i],PostList[i].toInt());
        socket->waitForConnected(1000);

        if(socket->state() == 3){
            ConnectSocketDescriptor << socket->socketDescriptor();
            emit sigStateSuccess(i+1,1);
            ConnectMachineNumber << i+1;
            ConnectMachineTCP << socket;
        }
        else{
            qDebug()<<"第"<<i+1<<"个无线串口连接失败";
        }
    }
    emit sigTCPStateTestEnd();
}


//TCP测试子线程
void runThread::TCPTestThread(int i,int num,qintptr Descriptor){
    QTcpSocket* socket = new QTcpSocket();
    socket->setSocketDescriptor(Descriptor);

    int testnum = 0;
    bool determine = 0;

    while (!determine) {
        if(testnum > 1){
            determine = 1;
            qDebug() << "第" << num+1 << "号机器激光无法打开，终止该机器测试";
            mutex.lock();
            MachineState[i] = 2;
            CommunicationSynchronizationList << 0;
            mutex.unlock();
            emit sigStateEnd(num+11,0);
            continue;
        }
        //发送前清空缓冲区
        socket->readAll();
        //发送激光常亮指令
        QByteArray ba;
        QByteArray OpenBa;

        if(MachineType != 1){
            OpenBa = QByteArray::fromHex("AA EE F0 00 00 00 00 F0 BB FF");
        }
        else{
            if(DoubleDirection == 1){
                OpenBa = QByteArray::fromHex("AA EE F0 00 00 00 00 F0 BB FF");
            }
            else{
                OpenBa = QByteArray::fromHex("AA EE F0 00 01 00 00 F0 BB FF");
            }
        }

        socket->write(OpenBa);
        qDebug()<<num<<"号机发送打开激光协议："<<OpenBa.toHex();

        socket->waitForBytesWritten(500);
        if(socket->waitForReadyRead(2000) == 0){
            qDebug() << "第" << num+1 << "号机器打开激光指令无回复";
            testnum++;
            continue;
        }
        ba = socket->readAll();

        if(ba.size() == 9){
            ba = QByteArray::fromHex("AA") + ba;
        }

        if(ba.size() != 10){
            if(socket->waitForReadyRead(3000)){
                ba.append(socket->readAll());
            }
        }
        qDebug()<<num<<"号机接收打开激光协议："<<ba.toHex();

        if(ba.size() == 0){
            qDebug() << "第" << num+1 << "号机器打开激光指令无回复";
            testnum++;
            continue;
        }

        QByteArray OpenLaserreply;
        if(MachineType != 1){
            if (MachineType == 0){
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 00 00 01 F0 BB FF");
            }
            else{
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 00 00 00 F0 BB FF");
            }
        }
        else{
            if(DoubleDirection == 1){
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 00 00 02 F0 BB FF");
            }
            else{
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 01 00 02 F0 BB FF");
            }
        }

        if(ba != OpenLaserreply){
            qDebug() << "第" << num+1 << "号机器激光打开失败" <<ba.toHex();
            testnum++;
            continue;
        }

        determine = 1;
        QThread::msleep(500);
    }


    emit sigStateSuccess(num+11,1);

    if(flag != 1){
        return;
    }

    //堵塞线程，等待其他样机
    mutex.lock();
    CommunicationSynchronizationList << 1;
    mutex.unlock();
    while (CommunicationSynchronizationList.size() != ConnectedMachinesTotalNumber) {
        if(flag != 1){
            return;
        }
        QThread::msleep(1000);
    }

    if(isCalibration){

        for(int PosNum = 0; PosNum < CalibrationLocatioList[MachineType].size(); PosNum++ ){

            while(CalibrationLocatioList[MachineType][PosNum] != CurrentPosition){
                if(flag != 1){
                    return;
                }
                QThread::msleep(500);
            }

            int ret = 0;
            bool determine = 0;
            int testnum = 0;

            while (!determine) {
                if(flag != 1){
                    ret = 0;
                    return;
                }
                if(testnum > 1){
                    qDebug() << "第" << num+1 << "号机器标定出错3次,取消该机器测试";
                    determine = 1;
                    ret = 1;
                    continue;
                }

                //发送前清空缓冲区
                socket->readAll();

                QByteArray ba;

                socket->write(CalibrationAgreementList[MachineType][PosNum]);
                qDebug()<<num<<"号机发送标定协议："<<CalibrationAgreementList[MachineType][PosNum].toHex();

                socket->waitForBytesWritten(1000);
                if(socket->waitForReadyRead(CalibrationTimeoutList[MachineType][PosNum]) == 0){
                    qDebug() << "第" << num+1 << "号机器发送标定协议无回复";
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                ba = socket->readAll();

                if(ba.size() != 10){
                    socket->waitForReadyRead(1000);
                    ba = ba + socket->readAll();
                }

                if(ba.size() == 9){
                    ba = QByteArray::fromHex("AA") + ba;
                }

                qDebug()<<num<<"号机接收标定协议："<<ba.toHex();

                if(ba.size() == 0){
                    qDebug() << "第" << num+1 << "号机器发送标定协议无回复";
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                if((uchar)ba[3] != 00){
                    qDebug() << "第" << num+1 << "号机器标定:" << CalibrationLocatioList[MachineType][PosNum] << "M失败:" <<ba.toHex();
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                QByteArray ba_head = QByteArray::fromHex("AA FE");
                QByteArray ba_end = QByteArray::fromHex("BB FF");
                if(ba.contains(ba_head) == false or ba.contains(ba_end) == false){
                    qDebug() << "第" << num+1 << "号机器标定:" << CalibrationLocatioList[MachineType][PosNum] << "M数据格式错误:" <<ba.toHex();
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                if (ba.indexOf(ba_head) != 0 or ba.indexOf(ba_end) != 8){
                    qDebug() << "第" << num+1 << "号机器标定:" << CalibrationLocatioList[MachineType][PosNum] << "M数据包头包尾位置错误:" <<ba.toHex();
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                determine = 1;
                QThread::msleep(500);
            }

            if(ret == 0){
                emit sigCalibrationData(num,PosNum,true);
                mutex.lock();
                MachineState[i] = 1;
                mutex.unlock();
            }
            else{
                emit sigCalibrationData(num,PosNum,false);
                mutex.lock();
                MachineState[i] = 2;
                mutex.unlock();
                emit sigStateEnd(num+11,2);
                return;
            }
        }
    }

    if(isAccuracyTest){
        for(int PosNum = 0; PosNum < TestLocationList[MachineType].size(); PosNum++ ){
            while(TestLocationList[MachineType][PosNum] != CurrentPosition){
                if(flag != 1){
                    return;
                }
                QThread::msleep(500);
            }

            int ret = 0;
            bool determine = 0;
            int testnum = 0;

            while (!determine) {
                if(flag != 1){
                    ret = 0;
                    return;
                }
                if(testnum > 1){
                    qDebug() << "第" << num+1 << "号机器测试出错3次,取消该机器测试";
                    determine = 1;
                    ret = 1;
                    continue;
                }

                //发送前清空缓冲区
                QByteArray ba;
                socket->readAll();
                //发送测距指令
                socket->write(TestProtocol);
                qDebug()<<num<<"号机发送测试协议："<<TestProtocol.toHex();

                socket->waitForBytesWritten(1000);
                if(socket->waitForReadyRead(TestTimeoutList[MachineType][PosNum]) == 0){
                    qDebug() << "第" << num+1 << "号机器发送测试协议无回复";
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                //处理接收数据
                ba = socket->readAll();

                if(ba.size() != 10){
                    socket->waitForReadyRead(3000);
                    ba = ba + socket->readAll();
                }

                if(ba.size() == 9){
                    ba = QByteArray::fromHex("AA") + ba;
                }

                qDebug()<<num<<"号机接收测试协议："<<ba.toHex();

                if(ba.size() == 0){
                    qDebug() << "第" << num+1 << "号机器发送测试协议无回复";
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                if((uchar)ba[3] != 00){
                    qDebug() << "第" << num+1 << "号机器测试:" << TestLocationList[MachineType][PosNum] << "M失败:" <<ba.toHex();
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                QByteArray ba_head = QByteArray::fromHex("AA FE FB");
                QByteArray ba_end = QByteArray::fromHex("BB FF");
                if(ba.contains(ba_head) == false or ba.contains(ba_end) == false){
                    qDebug() << "第" << num+1 << "号机器测试:" << TestLocationList[MachineType][PosNum] << "M数据格式错误:" <<ba.toHex();
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                if (ba.indexOf(ba_head) != 0 or ba.indexOf(ba_end) != 8){
                    qDebug() << "第" << num+1 << "号机器测试:" << TestLocationList[MachineType][PosNum] << "mM据包头包尾位置错误:" <<ba.toHex();
                    QByteArray ba = socket->readAll();
                    testnum++;
                    continue;
                }

                ba = ba.mid(4,4);
                QDataStream stream(&ba, QIODevice::ReadOnly);
                quint32 data;
                stream >> data;

                mutex.lock();
                emit sigTestData(num,PosNum,data);
                mutex.unlock();

                determine = 1;
                QThread::msleep(500);
            }
            if(ret == 0){
                mutex.lock();
                MachineState[i] = 1;
                mutex.unlock();
            }
            else{
                mutex.lock();
                MachineState[i] = 2;
                mutex.unlock();
                emit sigStateEnd(num+11,2);
                return;
            }
        }
    }
}


//串口测试子线程
void runThread::SerialPortTestThread(int num,QString SerialPortNumber){
    if(SerialPortNumber.size() == 0){
        mutex.lock();
        MachineState[num] = 2;
        MachineResult[num] = 0;
        CommunicationSynchronizationList << 0;
        mutex.unlock();
        emit sigStateEnd(num+21,0);
        return;
    }

    QSerialPort* SerialPort = new QSerialPort();
    SerialPort->setPortName(SerialPortNumber);
    SerialPort->setBaudRate(115200);
    SerialPort->setDataBits(QSerialPort::Data8);
    SerialPort->setParity(QSerialPort::NoParity);
    SerialPort->setStopBits(QSerialPort::OneStop);
    SerialPort->setFlowControl(QSerialPort::NoFlowControl);
    SerialPort->setReadBufferSize(1);
    if (!SerialPort->open(QIODevice::ReadWrite)) {
        SerialPort->close();
        qDebug() << "第" << num+1 << "号机器串口打开失败";
        mutex.lock();
        MachineState[num] = 2;
        CommunicationSynchronizationList << 0;
        mutex.unlock();
        emit sigStateEnd(num+21,0);
        return;
    }

    int testnum = 0;
    bool determine = 0;

    while (!determine) {
        if(testnum > 1){
            determine = 1;
            qDebug() << "第" << num+1 << "号机器激光无法打开，终止该机器测试";
            SerialPort->close();
            mutex.lock();
            MachineState[num] = 2;
            CommunicationSynchronizationList << 0;
            mutex.unlock();
            emit sigStateEnd(num+21,0);
            return;
        }
        //发送前清空缓冲区
        QByteArray clearba = SerialPort->readAll();

        //发送激光常亮指令
        QByteArray ba;
        QByteArray OpenBa;

        if(MachineType != 1){
            OpenBa = QByteArray::fromHex("AA EE F0 00 00 00 00 F0 BB FF");
        }
        else{
            if(DoubleDirection == 1){
                OpenBa = QByteArray::fromHex("AA EE F0 00 00 00 00 F0 BB FF");
            }
            else{
                OpenBa = QByteArray::fromHex("AA EE F0 00 01 00 00 F0 BB FF");
            }
        }

        SerialPort->write(OpenBa);
        qDebug()<<num<<"号机发送打开激光协议："<<OpenBa.toHex();

        SerialPort->waitForBytesWritten(1000);
        if (SerialPort->waitForReadyRead(3000)) {
            ba = SerialPort->readAll();
            while (SerialPort->waitForReadyRead(50)) {
                ba.append(SerialPort->readAll());
            }
        }

        if(ba.size() == 9){
            ba = QByteArray::fromHex("AA") + ba;
        }


        if(ba.size() != 10){
            if (SerialPort->waitForReadyRead(3000)) {
                ba.append(SerialPort->readAll());
                while (SerialPort->waitForReadyRead(50)) {
                    ba.append(SerialPort->readAll());
                }
            }
        }

        qDebug()<<num<<"号机接收打开激光协议："<<ba.toHex();

        if(ba.size() == 0){
            qDebug() << "第" << num+1 << "号机器打开激光指令无回复";
            testnum++;
            continue;
        }

        QByteArray OpenLaserreply;
        if(MachineType != 1){
            if (MachineType == 0){
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 00 00 01 F0 BB FF");
            }
            else{
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 00 00 00 F0 BB FF");
            }
        }
        else{
            if(DoubleDirection == 1){
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 00 00 02 F0 BB FF");
            }
            else{
                OpenLaserreply = QByteArray::fromHex("AA FE F0 00 01 00 02 F0 BB FF");
            }
        }

        if(ba != OpenLaserreply){
            qDebug() << "第" << num+1 << "号机器激光打开失败" <<ba.toHex();
            testnum++;
            continue;
        }

        determine = 1;
        QThread::msleep(500);
    }

    emit sigStateSuccess(num+21,1);

    if(flag != 1){
        SerialPort->close();
        return;
    }

    //堵塞线程，等待其他样机
    mutex.lock();
    CommunicationSynchronizationList << 1;
    mutex.unlock();
    while (CommunicationSynchronizationList.size() != ConnectedMachinesTotalNumber) {
        if(flag != 1){
            SerialPort->close();
            return;
        }
        QThread::msleep(1000);
    }

    if(isCalibration){
        for(int PosNum = 0; PosNum < CalibrationLocatioList[MachineType].size(); PosNum++ ){
            while(CalibrationLocatioList[MachineType][PosNum] != CurrentPosition){
                if(flag != 1){
                    SerialPort->close();
                    return;
                }
                QThread::msleep(500);
            }

            int ret = 0;
            bool determine = 0;
            int testnum = 0;

            //异步处理添加互斥锁
            mutex.lock();

            while (!determine) {
                if(flag != 1){
                    SerialPort->close();
                    ret = 0;
                    mutex.unlock();
                    return;
                }
                if(testnum > 0){
                    qDebug() << "第" << num+1 << "号机器标定出错1次,取消该机器测试";
                    determine = 1;
                    ret = 1;
                    continue;
                }

                //发送前清空缓冲区
                QByteArray clearba = SerialPort->readAll();

                QByteArray ba;
                SerialPort->write(CalibrationAgreementList[MachineType][PosNum]);

                qDebug()<<num<<"号机发送标定协议："<<CalibrationAgreementList[MachineType][PosNum].toHex();

                SerialPort->waitForBytesWritten(1000);
                if (SerialPort->waitForReadyRead(CalibrationTimeoutList[MachineType][PosNum])) {
                    ba = SerialPort->readAll();
                    while (SerialPort->waitForReadyRead(50)) {
                        ba.append(SerialPort->readAll());
                    }
                }


                if(ba.size() != 10){
                    if (SerialPort->waitForReadyRead(1000)) {
                        ba.append(SerialPort->readAll());
                        while (SerialPort->waitForReadyRead(50)) {
                            ba.append(SerialPort->readAll());
                        }
                    }
                }

                if(ba.size() == 9){
                    ba = QByteArray::fromHex("AA") + ba;
                }

                qDebug()<<num<<"号机接收标定协议："<<ba.toHex();

                if(ba.size() == 0){
                    qDebug() << "第" << num+1 << "号机器发送标定协议无回复";
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }

                if((uchar)ba[3] != 00){
                    qDebug() << "第" << num+1 << "号机器标定:" << CalibrationLocatioList[MachineType][PosNum] << "mm失败:" <<ba.toHex();
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }

                QByteArray ba_head = QByteArray::fromHex("AA FE");
                QByteArray ba_end = QByteArray::fromHex("BB FF");
                if(ba.contains(ba_head) == false or ba.contains(ba_end) == false){
                    qDebug() << "第" << num+1 << "号机器标定:" << CalibrationLocatioList[MachineType][PosNum] << "mm数据格式错误:" <<ba.toHex();
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }

                if (ba.indexOf(ba_head) != 0 or ba.indexOf(ba_end) != 8){
                    qDebug() << "第" << num+1 << "号机器标定:" << CalibrationLocatioList[MachineType][PosNum] << "mm数据包头包尾位置错误:" <<ba.toHex();
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }

                determine = 1;
                QThread::msleep(500);
            }

            if(ret == 0){
//                mutex.lock();
                emit sigCalibrationData(num,PosNum,true);
                MachineState[num] = 1;
//                mutex.unlock();
            }
            else{
//                mutex.lock();
                emit sigCalibrationData(num,PosNum,false);
                MachineState[num] = 2;
//                mutex.unlock();
                emit sigStateEnd(num+21,2);
                SerialPort->close();
                mutex.unlock();
                return;
            }

            mutex.unlock();
        }
    }

    if(isAccuracyTest){
        for(int PosNum = 0; PosNum < TestLocationList[MachineType].size(); PosNum++ ){
            while(TestLocationList[MachineType][PosNum] != CurrentPosition){
                if(flag != 1){
                    SerialPort->close();
                    return;
                }
                QThread::msleep(500);
            }

            int ret = 0;
            bool determine = 0;
            int testnum = 0;

            //异步处理添加互斥锁
            mutex.lock();

            while (!determine) {
                if(flag != 1){
                    SerialPort->close();
                    ret = 0;
                    mutex.unlock();
                    return;
                }
                if(testnum > 0){
                    qDebug() << "第" << num+1 << "号机器测试出错1次,取消该机器测试";
                    determine = 1;
                    ret = 1;
                    continue;
                }

                //发送前清空缓冲区
                QByteArray ba;
                SerialPort->write(TestProtocol);

                qDebug()<<num<<"号机发送测试协议："<<TestProtocol.toHex();

                SerialPort->waitForBytesWritten(1000);
                if (SerialPort->waitForReadyRead(TestTimeoutList[MachineType][PosNum])) {
                    ba = SerialPort->readAll();
                    while (SerialPort->waitForReadyRead(50)) {
                        ba.append(SerialPort->readAll());
                    }
                }

                if(ba.size() != 10){
                    if (SerialPort->waitForReadyRead(1000)) {
                        ba.append(SerialPort->readAll());
                        while (SerialPort->waitForReadyRead(50)) {
                            ba.append(SerialPort->readAll());
                        }
                    }
                }

                if(ba.size() == 9){
                    ba = QByteArray::fromHex("AA") + ba;
                }

                qDebug()<<num<<"号机接收测试协议："<<ba.toHex();

                if(ba.size() == 0){
                    qDebug() << "第" << num+1 << "号机器发送测试协议无回复";
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }

                if((uchar)ba[3] != 00){
                    qDebug() << "第" << num+1 << "号机器测试:" << TestLocationList[MachineType][PosNum] << "mm失败:" <<ba.toHex();
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }

                QByteArray ba_head = QByteArray::fromHex("AA FE FB");
                QByteArray ba_end = QByteArray::fromHex("BB FF");
                if(ba.contains(ba_head) == false or ba.contains(ba_end) == false){
                    qDebug() << "第" << num+1 << "号机器测试:" << TestLocationList[MachineType][PosNum] << "mm数据格式错误:" <<ba.toHex();
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }

                if (ba.indexOf(ba_head) != 0 or ba.indexOf(ba_end) != 8){
                    qDebug() << "第" << num+1 << "号机器测试:" << TestLocationList[MachineType][PosNum] << "mm据包头包尾位置错误:" <<ba.toHex();
                    QByteArray ba = SerialPort->readAll();
                    testnum++;
                    continue;
                }
                ba = ba.mid(4,4);
                QDataStream stream(&ba, QIODevice::ReadOnly);
                quint32 data;
                stream >> data;

//                mutex.lock();
                emit sigTestData(num,PosNum,data);
//                mutex.unlock();

                determine = 1;
                QThread::msleep(500);
            }
            if(ret == 0){
//                mutex.lock();
                MachineState[num] = 1;
//                mutex.unlock();
            }
            else{
//                mutex.lock();
                MachineState[num] = 2;
//                mutex.unlock();
                emit sigStateEnd(num+21,2);
                SerialPort->close();
                mutex.unlock();
                return;;
            }

            mutex.unlock();
        }
    }
    SerialPort->close();
}


//测试主线程
void runThread::slotRunTask(){
    if(MachineType == 0){
        zmccontrol->AbsoluteMotion(1,-CalibrationPulseList[0][1]);
    }
    else if(MachineType == 1){
        zmccontrol->AbsoluteMotion(1,-CalibrationPulseList[1][1]);
    }
    else{
        zmccontrol->AbsoluteMotion(1,-TestPulseList[2][0]);
    }


    LaserScintillationEnd = 0;
    OpenLaserEnd = 0;
    AbnormalTestState = 0;
    CurrentPosition = -1;
    MachineState = {};
    CommunicationSynchronizationList = {};
    MachineResult = {0,0,0};

    QThreadPool::globalInstance()->setMaxThreadCount(3);
    QFutureSynchronizer<void> synchronizer;

    if(CommunicationMode){
        for(int i = 0; i < ConnectMachineTCP.size(); i++){
            MachineState<<0;
        }
        for(int i = 0; i < MachineState.size(); i++){
            MachineState[i] = 0;
        }
        ConnectedMachinesTotalNumber = ConnectMachineTCP.size();

        for(int i = 0; i < ConnectMachineTCP.size(); i++){
            synchronizer.addFuture(QtConcurrent::run(this, &runThread::TCPTestThread,i,ConnectMachineNumber[i]-1,ConnectSocketDescriptor[i]));
        }
        while (CommunicationSynchronizationList.size() != ConnectMachineTCP.size()) {
            if(flag != 1){
                return;
            }
            QThread::msleep(800);
        }
    }
    else{
        for(int i = 0; i < 3; i++){
            MachineState<<0;
        }
        for(int i = 0; i < 3; i++){
            MachineState[i] = 0;
        }
        ConnectedMachinesTotalNumber = 3;

        for(int i = 0; i < 3; i++){
            synchronizer.addFuture(QtConcurrent::run(this, &runThread::SerialPortTestThread,i,SerialPortList[i]));
        }

        while (CommunicationSynchronizationList.size() != 3) {
            if(flag != 1){
                return;
            }
            QThread::msleep(800);
        }
    }

    int number = 0;
    foreach (int value,CommunicationSynchronizationList) {
        number += value;
    }

    if(flag != 1){
        return;
    }

    if(number == 0){
        emit sigprompt("无设备连接");
        flag = 0;
        emit sigTaksEnd(0);
        return;
    }

    if(flag != 1){
        return;
    }

    emit sigOpenLaser();

    while (!OpenLaserEnd) {
        if(flag != 1){
            return;
        }
        QThread::msleep(500);
    }

    //标定
    if(isCalibration){
        emit sigCalibration();

        if(flag != 1){
            return;
        }

        zmccontrol->AbsoluteMotion(1,-CalibrationPulseList[MachineType][0]);

        QThread::msleep(1000);

        if(flag != 1){
            return;
        }

        mutex.lock();
        CurrentPosition = CalibrationLocatioList[MachineType][0];
        mutex.unlock();
        int CalibrationNum = 1;
        int State = 0;

        while (isCalibration) {
            if(flag != 1){
                return;
            }

            while (State == 1) {

                if(CalibrationNum == CalibrationLocatioList[MachineType].size()){
                    isCalibration = 0;
                    for(int i = 0; i < MachineState.size(); i++){
                        if(MachineState[i] != 2){
                            MachineState[i] = 0;
                        }
                    }
                    QThread::msleep(500);
                    CurrentPosition = -1;
                    break;
                }

                if(flag != 1){
                    return;
                }

                State = 0;
                for(int i = 0; i < MachineState.size(); i++){
                    if(MachineState[i] != 2){
                        MachineState[i] = 0;
                    }
                }

                QThread::msleep(500);
                if(flag != 1){
                    return;
                }

                zmccontrol->AbsoluteMotion(1,-CalibrationPulseList[MachineType][CalibrationNum]);

                QThread::msleep(1000);
                if(flag != 1){
                    return;
                }
                mutex.lock();
                CurrentPosition = CalibrationLocatioList[MachineType][CalibrationNum];
                CalibrationSynchronizationList = {};
                mutex.unlock();

                CalibrationNum += 1;

                QThread::msleep(500);
            }

            State = 1;
            int Exit = 0;

            mutex.lock();
            for(int i = 0; i < MachineState.size(); i++){
                if(MachineState[i] != 1){
                    if(MachineState[i] == 2){
                        Exit += 1;
                        continue;
                    }
                    else{
                        State = 0;
                    }
                }
            }
            mutex.unlock();

            if(Exit == MachineState.size()){
                flag = 0;
                emit sigprompt("所有设备均断开连接");
                emit sigTaksEnd(0);
                return;
            }
            QThread::msleep(500);
        }
    }


    //测试
    if(isAccuracyTest){
        if(flag != 1){
            return;
        }

        zmccontrol->AbsoluteMotion(1,-TestPulseList[MachineType][0]);
        QThread::msleep(1000);
        if(flag != 1){
            return;
        }

        mutex.lock();
        CurrentPosition = TestLocationList[MachineType][0];
        mutex.unlock();

        int TestNum = 1;
        int State = 0;

        while (isAccuracyTest) {
            if(flag != 1){
                return;
            }
            while (State == 1) {

                if(TestNum == TestLocationList[MachineType].size()){
                    isAccuracyTest = 0;
                    for(int i = 0; i < MachineState.size(); i++){
                        if(MachineState[i] != 2){
                            MachineState[i] = 0;
                        }
                    }
                    QThread::msleep(500);
                    CurrentPosition = -1;
                    break;
                }

                if(flag != 1){
                    return;
                }
                State = 0;

                mutex.lock();
                for(int i = 0; i < MachineState.size(); i++){
                    if(MachineState[i] != 2){
                        MachineState[i] = 0;
                    }
                }
                mutex.unlock();

                QThread::msleep(500);
                if(flag != 1){
                    return;
                }

                zmccontrol->AbsoluteMotion(1,-TestPulseList[MachineType][TestNum]);

                QThread::msleep(1000);
                if(flag != 1){
                    return;
                }

                mutex.lock();
                CurrentPosition = TestLocationList[MachineType][TestNum];
                mutex.unlock();

                TestNum += 1;

                QThread::msleep(500);
            }
            State = 1;
            int Exit = 0;
            for(int i = 0; i < MachineState.size(); i++){
                if(MachineState[i] != 1){
                    if(MachineState[i] == 2){
                        Exit += 1;
                        continue;
                    }
                    else{
                        State = 0;
                    }
                }
            }
            if(Exit == MachineState.size()){
                flag = 0;
                emit sigprompt("所有设备均断开连接");
                emit sigTaksEnd(0);
                return;
            }
            QThread::msleep(500);
        }
    }

    synchronizer.waitForFinished();

    if(flag != 1){
        return;
    }

    if(MachineType == 0){
        zmccontrol->AbsoluteMotion(1,-CalibrationPulseList[0][1]);
    }
    else if(MachineType == 1){
        zmccontrol->AbsoluteMotion(1,-CalibrationPulseList[1][1]);
    }
    else{
        zmccontrol->AbsoluteMotion(1,-TestPulseList[2][0]);
    }

    emit sigTaksEnd(1);

    if(isMiniDetermineSerialPort == 1 and MachineType == 2){
        Determineflag = 1;
        emit sigSerialPortJudgmentQualified();
    }
}


//协议解析
float runThread::ProtocolAnalysis(QByteArray ba){
    quint32 word = quint32((quint8(ba.at(0)) << 24) |
                           (quint8(ba.at(1)) << 16) |
                           (quint8(ba.at(2)) <<  8) |
                           (quint8(ba.at(3)) <<  0));
    const float *f = reinterpret_cast<const float *>(&word);
    return *f;
}

void runThread::slotSerialPortJudgmentQualified(){
    while (Determineflag) {
        QList<QString> SerialPortsList = {};
        foreach(const QSerialPortInfo &info, QSerialPortInfo::availablePorts()){
            SerialPortsList << info.portName();
        }
        QList<int> CloseSerialPortsList = {};

        for(int i = 0; i < JudgmentSerialPortList.size(); i++) {
            if(!SerialPortsList.contains(JudgmentSerialPortList[i])){
                qDebug()<< MachineNameList[i] << "串口：" << JudgmentSerialPortList[i] << " 已断开";
                CloseSerialPortsList << i;
            }
        }

        for(int i = 0; i < CloseSerialPortsList.size(); i++){
            JudgmentSerialPortList.removeAt(CloseSerialPortsList[i]);
            MachineNameList.removeAt(CloseSerialPortsList[i]);
        }

        if(JudgmentSerialPortList.size() == 0){
            Determineflag = 0;
            qDebug()<< "机器串口全部已断开";
            break;
        }
        QThread::msleep(500);
    }
    Determineflag = 0;
}

