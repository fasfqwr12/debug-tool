#include "mainwindow.h"
#include "ui_mainwindow.h"
#include <QTimer>
#include <QDebug>
#include <QCoreApplication>
#include <QThread>
#include <QMessageBox>
#include <QDir>
#include <QFile>
#include <QFileDialog>
#include <QProcess>
#include <QDataStream>
#include <QKeyEvent>
#include <QDateTime>
#include "MESDataUploadThread.h"


MainWindow::MainWindow(QWidget *parent)
    : QMainWindow(parent)
    , ui(new Ui::MainWindow)
{
    ui->setupUi(this);

    QWidget::setWindowTitle("相位标定设备上位机");

    //运行线程
    p_runThread = new runThread;
    QThread *Thread = new QThread;
    p_runThread->moveToThread(Thread);
    Thread->start();

    //运行MES线程
    p_MESDataUploadThread = new MESDataUploadThread;
    QThread *MESThread = new QThread;
    p_MESDataUploadThread->moveToThread(MESThread);
    MESThread->start();

    zmccontrol = new ZMCControl();
    p_serialportip = new SerialPortIP();
    p_pulsestandardinterface = new PulseStandardInterface();
    p_scanbarcode = new ScanBarcode();

    p_runThread->zmccontrol = zmccontrol;

    for(int i = 1; i < 7; i++){
        ColorStatusSettings(i,0);
    }
    for(int i = 11; i < 14; i++){
        ColorStatusSettings(i,0);
    }

    connect(p_MESDataUploadThread,SIGNAL(sigMESUploadError()),this,SLOT(slotMESUploadError()));

    connect(p_scanbarcode,SIGNAL(sigMachineCode(QList<QString>)),this,SLOT(slotMachineCode(QList<QString>)));

    connect(p_pulsestandardinterface,SIGNAL(sigTransferCalibrationLocatioList(QList<QList<int>>)),this,SLOT(slotTransferCalibrationLocatioList(QList<QList<int>>)));
    connect(p_pulsestandardinterface,SIGNAL(sigTransferTestLocationList(QList<QList<int>>)),this,SLOT(slotTransferTestLocationList(QList<QList<int>>)));
    connect(p_pulsestandardinterface,SIGNAL(sigTransferCalibrationPulseList(QList<QList<int>>)),this,SLOT(slotTransferCalibrationPulseList(QList<QList<int>>)));
    connect(p_pulsestandardinterface,SIGNAL(sigTransferTestPulseList(QList<QList<int>>)),this,SLOT(slotTransferTestPulseList(QList<QList<int>>)));
    connect(p_pulsestandardinterface,SIGNAL(sigTransferErrorStandardList(QList<QList<int>>)),this,SLOT(slotTransferErrorStandardList(QList<QList<int>>)));
    connect(p_pulsestandardinterface,SIGNAL(sigTransferCalibrationTimeoutList(QList<QList<int>>)),this,SLOT(slotTransferCalibrationTimeoutList(QList<QList<int>>)));
    connect(p_pulsestandardinterface,SIGNAL(sigTransferTestTimeoutList(QList<QList<int>>)),this,SLOT(slotTransferTestTimeoutList(QList<QList<int>>)));

    connect(p_serialportip,SIGNAL(sigTransferIp(QList<QString>)),this,SLOT(slotTransferIp(QList<QString>)));
    connect(p_serialportip,SIGNAL(sigTransferPost(QList<QString>)),this,SLOT(slotTransferPost(QList<QString>)));

    connect(p_runThread,SIGNAL(sigOpenLaser()),this,SLOT(slotOpenLaser()));
    connect(p_runThread,SIGNAL(sigLaserScintillation()),this,SLOT(slotLaserScintillation()));
    connect(p_runThread,SIGNAL(sigTaksEnd(int)),this,SLOT(slotTaksEnd(int)));
    connect(p_runThread,SIGNAL(sigStateEnd(int,int)),this,SLOT(slotStateEnd(int,int)));
    connect(p_runThread,SIGNAL(sigStateSuccess(int,int)),this,SLOT(slotStateSuccess(int,int)));
    connect(p_runThread,SIGNAL(sigprompt(QString)),this,SLOT(slotprompt(QString)));
    connect(p_runThread,SIGNAL(sigTCPStateTestEnd()),this,SLOT(slotTCPStateTestEnd()));
    connect(p_runThread,SIGNAL(sigCalibrationData(int,int,bool)),this,SLOT(slotCalibrationData(int,int,bool)));
    connect(p_runThread,SIGNAL(sigTestData(int,int,float)),this,SLOT(slotTestData(int,int,float)));

    p_pulsestandardinterface->GetPulse();
    p_serialportip->GetIp();

    AdjustWindow();

    ui->PB_Test->setStyleSheet("border:1px solid;border-radius:15px;background-color:rgba(0,255,0,200);");

    on_CB_MachineType_currentIndexChanged(0);

    //持续获取数据
    QTimer *timer = new QTimer(this);
    connect(timer,SIGNAL(timeout()), this, SLOT(slotTimer()));
    timer->start(100);

//    if(ReadCurrentWifi() != "相位标定设备专用"){
//        if(ConnectWIFI("相位标定设备专用") == false){
//            qDebug()<<"指定WIFI连接失败";
//        }
//        else {
//            on_PB_TCPStateTest_clicked();
//        }
//    }
//    else {
//        on_PB_TCPStateTest_clicked();
}


MainWindow::~MainWindow()
{
    delete ui;
}


//脉冲、IP等参数接收
void MainWindow::slotTransferCalibrationLocatioList(QList<QList<int>> list){
    CalibrationLocatioList = list;
    p_runThread->CalibrationLocatioList = list;
    p_runThread->CalibrationAgreementList = {};

    for (int i = 0; i < 3; i++) {
        QList<int> Calibration = list[i];
        QList<QByteArray> AgreementList;
        for(int j = 0; j < Calibration.size(); j++){
            QByteArray ba = QByteArray::fromHex("AA EE");
            ba += QByteArray::fromHex("F" + QByteArray::number(j+1, 16));
            ba += QByteArray::fromHex("0000");
            ba += QByteArray::fromHex(QByteArray::number(Calibration[j], 16));
            ba += QByteArray::fromHex("F" + QByteArray::number(j+1, 16));
            ba += QByteArray::fromHex("BB FF");

            qDebug()<<ba.toHex();
            AgreementList.append(ba);

        }
        p_runThread->CalibrationAgreementList.append(AgreementList);
    }
}
void MainWindow::slotTransferTestLocationList(QList<QList<int>> list){
    TestLocationList = list;
    p_runThread->TestLocationList = list;
}
void MainWindow::slotTransferCalibrationPulseList(QList<QList<int>> list){
    CalibrationPulseList = list;
    p_runThread->CalibrationPulseList = list;
}
void MainWindow::slotTransferTestPulseList(QList<QList<int>> list){
    TestPulseList = list;
    p_runThread->TestPulseList = list;
}
void MainWindow::slotTransferErrorStandardList(QList<QList<int>>  list){
    ErrorStandardList = list;
}
void MainWindow::slotTransferCalibrationTimeoutList(QList<QList<int>> list){
    p_runThread->CalibrationTimeoutList = list;
}
void MainWindow::slotTransferTestTimeoutList(QList<QList<int>> list){
    p_runThread->TestTimeoutList = list;
}
void MainWindow::slotTransferIp(QList<QString> ip){
    IpList = ip;
    p_runThread->IpList = ip;
}
void MainWindow::slotTransferPost(QList<QString> post){
    PostList = post;
    p_runThread->PostList = post;
}
void MainWindow::slotCommunicationMode(int mode){
    ui->tabWidget->setCurrentIndex(mode);
    p_runThread->CommunicationMode = mode;
    CommunicationMode = mode;
}


//读取设备参数信息
void MainWindow::DeviceParameter(){
    ui->label_ProgramTitle_1->setText(FStationName);
    ui->label_ProgramTitle_2->setText(FMachineCode);
    ui->label_ProgramTitle_3->setText(FCheckUser);
}


//测试结果接收
void MainWindow::slotTestData(int MachineNum,int Num,float data){
    int g = 1;
    if(isCalibration){
        if(MachineType == 2){
            g = 4;
        }
        else{
            g = 3;
        }
    }

    int TestPos = TestLocationList[MachineType][Num];
    QTableWidgetItem *item = new QTableWidgetItem();
    item->setText(QString::number(data));

    if(Num == 0){
        QTableWidgetItem *itemend = new QTableWidgetItem("合格");
        itemend->setBackground(QBrush(QColor(0, 255, 0)));
        ui->tableWidget->setItem(MachineNum, ui->tableWidget->columnCount()-1, itemend);
        p_runThread->MachineResult[MachineNum] = 1;
    }

    if(abs(data-TestPos) > ErrorStandardList[MachineType][Num]){
        QTableWidgetItem *itemend = new QTableWidgetItem("不合格");
        itemend->setBackground(QBrush(QColor(255, 0, 0)));
        ui->tableWidget->setItem(MachineNum, ui->tableWidget->columnCount()-1, itemend);
        item->setBackground((QColor(255, 0, 0)));
        p_runThread->MachineResult[MachineNum] = 0;
    }
    else{
        item->setBackground(QBrush(QColor(0, 255, 0)));
    }
    ui->tableWidget->setItem(MachineNum, Num+g, item);
}


//标定结果接收
void MainWindow::slotCalibrationData(int MachineNum,int Num,bool result){
    int g = 1;
    if(isAccuracyTest){
        g = 2;
    }

    QTableWidgetItem *item;

    if(Num == 0){
        QTableWidgetItem *itemend = new QTableWidgetItem("合格");
        itemend->setBackground(QBrush(QColor(0, 255, 0)));
        ui->tableWidget->setItem(MachineNum, ui->tableWidget->columnCount() - g, itemend);
    }

    if(!result){
        item = new QTableWidgetItem("标定失败");
        QTableWidgetItem *itemend = new QTableWidgetItem("不合格");
        itemend->setBackground(QBrush(QColor(255, 0, 0)));
        ui->tableWidget->setItem(MachineNum, ui->tableWidget->columnCount() -g, itemend);
        item->setBackground((QColor(255, 0, 0)));
    }
    else{
        item = new QTableWidgetItem("标定成功");
        item->setBackground(QBrush(QColor(0, 255, 0)));
    }
    ui->tableWidget->setItem(MachineNum, Num+1, item);
}


//接收机器编码
void MainWindow::slotMachineCode(QList<QString> MachineCode){
    for (int i = 0; i < MachineCode.size(); i++) {
        QTableWidgetItem *item = new QTableWidgetItem(MachineCode[i]);
        ui->tableWidget->setItem(i, 0, item);
    }
}


//弹出提示
void MainWindow::slotprompt(QString data){
    QMessageBox::information(NULL,"提示",data);
}


//MES数据上传错误
void MainWindow::slotMESUploadError(){
    p_MESDataUploadThread->MESDataUploadFlag = false;
    ui->PB_MESDataUpload->setText("数据开始上传MES");
    ui->label_ProgramTitle_6->setText("未上传");
}


//连接设备
void MainWindow::on_PB_DeviceConnection_clicked()
{
    if(ui->PB_DeviceConnection->text() == "已连接"){
        zmccontrol->DisConnect();
        ui->PB_DeviceConnection->setText("已断开连接");
        return;
    }

    QString ip1 = ui->LE_DeviceIP->text();
    char *ip = ip1.toLatin1().data();
    int ret = zmccontrol->DeviceConnection(ip);
    if(ret == 0){
        QMessageBox::information(NULL,"提示","控制卡连接失败");
        return;
    }

    ui->PB_DeviceConnection->setText("已连接");
}


//设备运动
void MainWindow::on_PB_Motion_clicked()
{
    if(ui->PB_DeviceConnection->text() != "已连接"){
        QMessageBox::information(NULL,"提示","设备未连接");
        return;
    }

    int Pulse = ui->SB_Pulse->value();

    ui->PB_Motion->setEnabled(0);
    ui->PB_Reset->setEnabled(0);
    int ret = zmccontrol->AbsoluteMotion(1,-Pulse);
    ui->PB_Motion->setEnabled(1);
    ui->PB_Reset->setEnabled(1);
    if(ret == 0){
        QMessageBox::information(NULL,"提示","运动失败");
        return;
    }
}


//设备复位
void MainWindow::on_PB_Reset_clicked()
{
    if(ui->PB_DeviceConnection->text() != "已连接"){
        QMessageBox::information(NULL,"提示","设备未连接");
        return;
    }

    ui->PB_Motion->setEnabled(0);
    ui->PB_Reset->setEnabled(0);
    int ret = zmccontrol->Reset(1);
    ui->PB_Motion->setEnabled(1);
    ui->PB_Reset->setEnabled(1);

    if(ret == 0){
        QMessageBox::information(NULL,"提示","运动失败");
        return;
    }
}


//打开脉冲设置界面
void MainWindow::on_PB_PulseInterface_clicked()
{
    p_pulsestandardinterface->show();
}


//激光常亮选择框
void MainWindow::slotOpenLaser(){
    int ret = QMessageBox::question(nullptr, "确认", "是否对光完成", QMessageBox::Yes | QMessageBox::No);
    if (ret == QMessageBox::Yes) {
        p_runThread->OpenLaserEnd = 1;
    }
    else {
        qDebug() << "取消测试";
        p_runThread->flag = 0;
        slotTaksEnd(0);
    }
}


//激光闪烁选择框
void MainWindow::slotLaserScintillation(){
    int ret = QMessageBox::question(nullptr, "确认", "是否观察光斑闪烁完成", QMessageBox::Yes | QMessageBox::No);
    if (ret == QMessageBox::Yes) {
        p_runThread->LaserScintillationEnd = 1;
    }
    else {
        qDebug() << "取消测试";
        p_runThread->flag = 0;
        slotTaksEnd(0);
    }
}

 
//连接成功设备
void MainWindow::slotStateSuccess(int i,int s){
    if(i > 20){
        QTableWidgetItem *item = new QTableWidgetItem(ui->tableWidget->item(i-21,0)->text());
        item->setBackground(QBrush(QColor(0, 255, 0)));
        ui->tableWidget->setItem(i-21, 0, item);
        ColorStatusSettings(i-10,s);
    }
    else{
        if(i>10){
            QTableWidgetItem *item = new QTableWidgetItem(ui->tableWidget->item(i-11,0)->text());
            item->setBackground(QBrush(QColor(0, 255, 0)));
            ui->tableWidget->setItem(i-11, 0, item);
            ColorStatusSettings(i-7,s);
        }
        else{
            ColorStatusSettings(i,s);
        }
    }
}


//连接失败设备
void MainWindow::slotStateEnd(int i,int s){
    if(i > 20){
        if(s == 2){
            QTableWidgetItem *item = new QTableWidgetItem(ui->tableWidget->item(i-21,0)->text() + " 异常");
            item->setBackground(QBrush(QColor(255, 255, 0)));
            ui->tableWidget->setItem(i-21, 0, item);
        }
        else{
            QTableWidgetItem *item = new QTableWidgetItem(ui->tableWidget->item(i-21,0)->text() + " 未连接");
            item->setBackground(QBrush(QColor(255, 0, 0)));
            ui->tableWidget->setItem(i-21, 0, item);
        }
        ColorStatusSettings(i-10,s);
    }
    else{
        if(s == 2){
            QTableWidgetItem *item = new QTableWidgetItem(ui->tableWidget->item(i-11,0)->text() + " 异常");
            item->setBackground(QBrush(QColor(255, 255, 0)));
            ui->tableWidget->setItem(i-11, 0, item);
        }
        else{
            QTableWidgetItem *item = new QTableWidgetItem(ui->tableWidget->item(i-11,0)->text() + " 未连接");
            item->setBackground(QBrush(QColor(255, 0, 0)));
            ui->tableWidget->setItem(i-11, 0, item);
        }
        ColorStatusSettings(i-7,s);
    }
}


//开始获取机器编码
bool MainWindow::ObtainMachineCode(){
    p_scanbarcode->InterfaceState = false;
    p_scanbarcode->InterfaceResult = false;

    p_scanbarcode->show();
    bool IfComplete = p_scanbarcode->InterfaceState;
    while(IfComplete == false){
        QCoreApplication::processEvents(QEventLoop::AllEvents, 100);
        IfComplete = p_scanbarcode->InterfaceState;
    }

    return p_scanbarcode->InterfaceResult;
}


//测试
void MainWindow::on_PB_Test_clicked()
{
    p_runThread->Determineflag = 0;

    if(ui->PB_Test->text() != "开始测试"){
        p_runThread->flag = 0;
        slotTaksEnd(0);
        return;
    }

//    if(ui->PB_DeviceConnection->text() != "已连接"){
//        QMessageBox::information(NULL,"提示","设备未连接");
//        return;
//    }

//    if(isEmergencyStop == 0){
//        QMessageBox::information(NULL,"提示","急停状态");
//        return;
//    }

    if(ui->CB_Calibration->isChecked() == 0 and ui->CB_AccuracyTest->isChecked() == 0){
        QMessageBox::information(NULL,"提示","未选择测试项");
        return;
    }

    if(ui->CB_SerialPortAutoAllocation->isChecked()){
        if(!SerialPortAutoAllocation()){
            return;
        }
    }

    if(CommunicationMode){
        if(ui->L_1_TCPState->text() != "已连接" and ui->L_2_TCPState->text() != "已连接" and ui->L_3_TCPState->text() != "已连接"){
            QMessageBox::information(NULL,"提示","无线串口均未连接");
            return;
        }
        for(int i = 4; i < 7; i++){
            ColorStatusSettings(i,0);
        }
        ui->PB_TCPStateTest->setText("无线串口连接状态测试");
    }
    else{
        if(ui->CB_SerialPort_1->currentText().size() == 0 and ui->CB_SerialPort_2->currentText().size() == 0 and ui->CB_SerialPort_3->currentText().size() == 0){
            QMessageBox::information(NULL,"提示","串口号均为空");
            return;
        }

        if(ui->CB_SerialPort_1->currentText().size() != 0){
            if(ui->CB_SerialPort_1->currentText() == ui->CB_SerialPort_2->currentText() or ui->CB_SerialPort_1->currentText() == ui->CB_SerialPort_3->currentText()){
                QMessageBox::information(NULL,"提示","有串口号相同");
                return;
            }
        }
        if(ui->CB_SerialPort_2->currentText().size() != 0){
            if(ui->CB_SerialPort_2->currentText() == ui->CB_SerialPort_3->currentText()){
                QMessageBox::information(NULL,"提示","有串口号相同");
                return;
            }
        }

        for(int i = 11; i < 14; i++){
            ColorStatusSettings(i,0);
        }
        ui->PB_TCPStateTest->setText("串口连接测试");

        p_runThread->SerialPortList = {ui->CB_SerialPort_1->currentText(),ui->CB_SerialPort_2->currentText(),ui->CB_SerialPort_3->currentText()};
        p_runThread->JudgmentSerialPortList = {};
        p_runThread->MachineNameList = {};

        if(ui->CB_SerialPort_1->currentText().size() != 0){
            p_runThread->JudgmentSerialPortList << ui->CB_SerialPort_1->currentText();
            p_runThread->MachineNameList << "1号机";
        }
        if(ui->CB_SerialPort_2->currentText().size() != 0){
            p_runThread->JudgmentSerialPortList << ui->CB_SerialPort_2->currentText();
            p_runThread->MachineNameList << "2号机";
        }
        if(ui->CB_SerialPort_3->currentText().size() != 0){
            p_runThread->JudgmentSerialPortList << ui->CB_SerialPort_3->currentText();
            p_runThread->MachineNameList << "3号机";
        }

    }

    SerialPortList = {};

    p_runThread->isMiniDetermineSerialPort = ui->CB_MiniDetermineSerialPort->isChecked();

    FileTestItemName = "";

    if(ui->CB_Calibration->isChecked() == 1){
        FileTestItemName = FileTestItemName + "标定";
    }
    if(ui->CB_AccuracyTest->isChecked() == 1){
        FileTestItemName = FileTestItemName + "测试";
    }

    ui->tableWidget->clearContents();

    ui->label_ProgramTitle_4->setText("测试中");
    ui->PB_Test->setText("测试中");
    ui->PB_Test->setStyleSheet("border:1px solid;border-radius:15px;background-color:rgba(255,0,0,200);");
    ui->PB_Motion->setEnabled(0);
    ui->PB_Reset->setEnabled(0);
    ui->PB_TCPStateTest->setEnabled(0);

    if(ui->CB_Calibration->isChecked()){
        p_runThread->isCalibration = 1;
        isCalibration = 1;
    }
    else{
        p_runThread->isCalibration = 0;
        isCalibration = 0;
    }

    if(ui->CB_AccuracyTest->isChecked()){
        p_runThread->isAccuracyTest = 1;
        isAccuracyTest = 1;
    }
    else{
        p_runThread->isAccuracyTest = 0;
        isAccuracyTest = 0;
    }

    p_runThread->flag = 1;

    if(ObtainMachineCode() == false){
        slotTaksEnd(0);
        return;
    }

    emit p_runThread->sigTask();
}


//测试结束
void MainWindow::slotTaksEnd(int i){
    p_runThread->flag = 0;
    ui->label_ProgramTitle_4->setText("未测试");
    ui->PB_Test->setText("开始测试");
    ui->PB_Test->setStyleSheet("border:1px solid;border-radius:15px;background-color:rgba(0,255,0,200);");
    ui->PB_Motion->setEnabled(1);
    ui->PB_Reset->setEnabled(1);

    ui->PB_TCPStateTest->setEnabled(1);

//    if(i == 1){
//        SaveResults();
//    }
}

void MainWindow::slotTCPStateTestEnd(){
    ui->PB_TCPStateTest->setEnabled(1);
    ui->PB_TCPStateTest->setText("测试完成");
}


//储存测试完成的数据到文件
void MainWindow::SaveResults(){
    int Total = 0;
    for(int rows = 0; rows < 3; rows++) {
        if(ui->tableWidget->item(rows,0) != NULL){
            Total += 1;
        }
    }
    if(Total == 0){
        QMessageBox::information(NULL,"提示","无可上传数据，请检查机器编码是否为空");
        return;
    }

    QString NewTime = QDateTime::currentDateTime().toString("yyyy-MM-dd-hh-mm-ss");

    QString Fdata = FStationName + ":" + FMachineCode + ":" + FCheckUser;

    QString Path = QDir::currentPath() + "/data/" + FileTestItemName + "-" + NewTime + "@待上传.txt";

    QFile file(Path);
    if(file.open(QIODevice::ReadWrite) != true){
        QMessageBox::information(NULL,"提示","文件打开失败");
        return;
    }

    QTextStream out(&file);

    out << Fdata<< endl;

    int columnCount = ui->tableWidget->columnCount();

    int Interval = 1;
    if(ui->CB_AccuracyTest->isChecked() == 1){
        Interval += 1;
    }

    int FailuresNumber = 0;

    for(int rows = 0; rows < 3; rows++) {
        QString data;
        QTableWidgetItem *item = ui->tableWidget->item(rows,0);

        if(item != NULL and item->text().indexOf("无编号") == -1 and item->text().indexOf("异常") == -1 and item->text().indexOf("未连接") == -1){
            data = item->text() + "@";
        }
        else{
            FailuresNumber += 1;
            continue;
        }

        if(ui->CB_Calibration->isChecked() == 1){
            if(ui->tableWidget->item(rows,columnCount-Interval)->text() == "合格"){
                data = data + "5,20,25||OK,OK,OK";
            }
            else{
                int WrongAngle = ui->tableWidget->item(rows,columnCount-1)->text().toInt();
                for (int w = 0; w < 3; w++) {
                    if(WrongAngle != CalibrationLocatioList[MachineType][w]){
                        data = data + QString::number(CalibrationLocatioList[MachineType][w]) + ",";
                    }
                    else{
                        data = data + QString::number(CalibrationLocatioList[MachineType][w]) + "||";
                        break;
                    }
                }
                for (int w = 0; w < 3; w++) {
                    if(WrongAngle != CalibrationLocatioList[MachineType][w]){
                        data = data + "OK,";
                    }
                    else{
                        data = data + "NG";
                        break;
                    }
                }
            }

            if(ui->tableWidget->item(rows,columnCount-Interval)->text() == "合格"){
                data = data + "@OK";
            }
            else{
                data = data + "@NG";
            }
        }

        if(ui->CB_AccuracyTest->isChecked() == 1){
            if(data.right(1) != "@"){
                data = data + "@";
            }
            for(int i = 0; i < TestLocationList[MachineType].size(); i++){
                if(i == TestLocationList[MachineType].size()-1){
                    data = data + QString::number(TestLocationList[MachineType][i]) + "||";
                }
                else{
                    data = data + QString::number(TestLocationList[MachineType][i]) + ",";
                }
            }

            if(ui->CB_Calibration->isChecked() == 1){
                for (int d = 0; d < TestLocationList[MachineType].size(); d++) {
                    if(d == TestLocationList[MachineType].size()-1){
                        data = data + ui->tableWidget->item(rows,d+4)->text() + "||";
                    }
                    else{
                        data = data + ui->tableWidget->item(rows,d+4)->text() + ",";
                    }
                }
            }
            else{
                for (int d = 0; d < TestLocationList[MachineType].size(); d++) {
                    if(d == TestLocationList[MachineType].size()-1){
                        data = data + ui->tableWidget->item(rows,d+1)->text() + "||";
                    }
                    else{
                        data = data + ui->tableWidget->item(rows,d+1)->text() + ",";
                    }
                }
            }

            for(int i = 0; i < ErrorStandardList.size(); i++){
                if(i == ErrorStandardList.size()-1){
                    data = data + QString::number(ErrorStandardList[MachineType][i]);
                }
                else{
                    data = data + QString::number(ErrorStandardList[MachineType][i]) + ",";
                }
            }

            if(ui->tableWidget->item(rows,columnCount-1)->text() == "合格"){
                data = data + "@OK";
            }
            else{
                data = data + "@NG";
            }
        }
        if(data != NULL){
            out <<data<< endl;
        }
    }

    file.close();

    if(FailuresNumber == 10){
        QFile::remove(Path);
    }
}


//表格表头设置
void MainWindow::AdjustWindow()
{
    int AccuracyTestState = ui->CB_AccuracyTest->isChecked();
    int CalibrationState = ui->CB_Calibration->isChecked();

    ui->tableWidget->clear();

    if(AccuracyTestState){
        if(CalibrationState){
            QList<QString> NameList;
            NameList << QString("机器编码");

            for(auto CalibrationName:CalibrationLocatioList[MachineType]){
                NameList << QString("标定 %1MM").arg(CalibrationName);
            }
            for(auto TestName:TestLocationList[MachineType]){
                NameList << QString("测试 %1MM").arg(TestName);
            }

            if(NameList.size() == 0){
                return;
            }
            NameList << QString("标定结果");
            NameList << QString("测试结果");

            ui->tableWidget->setColumnCount(NameList.size());
            ui->tableWidget->setRowCount(3);
            ui->tableWidget->setHorizontalHeaderLabels(NameList);

            for(int j = 0; j < NameList.size(); j++){
                ui->tableWidget->setColumnWidth(j, 120);
            }
            for(int n = 0; n < 3; n++){
                ui->tableWidget->setRowHeight(n, 120);
            }
            QMainWindow::setFixedSize(480+NameList.size()*120,500);
        }

        else{
            QList<QString> NameList;
            NameList << QString("机器编码");

            for(auto TestName:TestLocationList[MachineType]){
                NameList << QString("测试 %1MM").arg(TestName);
            }

            if(NameList.size() == 0){
                return;
            }
            NameList << QString("测试结果");

            ui->tableWidget->setColumnCount(NameList.size());
            ui->tableWidget->setRowCount(3);
            ui->tableWidget->setHorizontalHeaderLabels(NameList);

            for(int j = 0; j < NameList.size(); j++){
                ui->tableWidget->setColumnWidth(j, 120);
            }
            for(int n = 0; n < 3; n++){
                ui->tableWidget->setRowHeight(n, 120);
            }
            QMainWindow::setFixedSize(480+NameList.size()*120,500);
        }
    }

    else{
        QList<QString> NameList;
        NameList << QString("机器编码");

        for(auto CalibrationName:CalibrationLocatioList[MachineType]){
            NameList << QString("标定 %1MM").arg(CalibrationName);
        }

        if(NameList.size() == 0){
            return;
        }
        NameList << QString("标定结果");

        ui->tableWidget->setColumnCount(NameList.size());
        ui->tableWidget->setRowCount(3);
        ui->tableWidget->setHorizontalHeaderLabels(NameList);

        for(int j = 0; j < NameList.size(); j++){
            ui->tableWidget->setColumnWidth(j, 120);
        }
        for(int n = 0; n < 3; n++){
            ui->tableWidget->setRowHeight(n, 120);
        }
        QMainWindow::setFixedSize(480+NameList.size()*120,500);
    }
}


//连接指示灯
void MainWindow::ColorStatusSettings(int i,int s){
    switch(s) {
        case 0:
            switch (i) {
                case 1:
                    ui->L_1_TCPState->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_TCPState->setText("未连接");
                    break;
                case 2:
                    ui->L_2_TCPState->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_TCPState->setText("未连接");
                    break;
                case 3:
                    ui->L_3_TCPState->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_TCPState->setText("未连接");
                    break;
                case 4:
                    ui->L_1_Device->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_Device->setText("未连接");
                    break;
                case 5:
                    ui->L_2_Device->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_Device->setText("未连接");
                    break;
                case 6:
                    ui->L_3_Device->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_Device->setText("未连接");
                    break;
                case 11:
                    ui->L_1_SerialPort->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_SerialPort->setText("未连接");
                    break;
                case 12:
                    ui->L_2_SerialPort->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_SerialPort->setText("未连接");
                    break;
                case 13:
                    ui->L_3_SerialPort->setStyleSheet("QLabel{background-color: rgb(255, 0, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_SerialPort->setText("未连接");
                    break;
            }
            break;
        case 1:
            switch (i) {
                case 1:
                    ui->L_1_TCPState->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_TCPState->setText("已连接");
                    break;
                case 2:
                    ui->L_2_TCPState->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_TCPState->setText("已连接");
                    break;
                case 3:
                    ui->L_3_TCPState->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_TCPState->setText("已连接");
                    break;
                case 4:
                    ui->L_1_Device->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_Device->setText("已连接");
                    break;
                case 5:
                    ui->L_2_Device->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_Device->setText("已连接");
                    break;
                case 6:
                    ui->L_3_Device->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_Device->setText("已连接");
                    break;
                case 11:
                    ui->L_1_SerialPort->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_SerialPort->setText("已连接");
                    break;
                case 12:
                    ui->L_2_SerialPort->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_SerialPort->setText("已连接");
                    break;
                case 13:
                    ui->L_3_SerialPort->setStyleSheet("QLabel{background-color: rgb(0, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_SerialPort->setText("已连接");
                    break;
            }
            break;
        case 2:
            switch (i) {
                case 1:
                    ui->L_1_TCPState->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_TCPState->setText("异常");
                    break;
                case 2:
                    ui->L_2_TCPState->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_TCPState->setText("异常");
                    break;
                case 3:
                    ui->L_3_TCPState->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_TCPState->setText("异常");
                    break;
                case 4:
                    ui->L_1_Device->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_Device->setText("异常");
                    break;
                case 5:
                    ui->L_2_Device->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_Device->setText("异常");
                    break;
                case 6:
                    ui->L_3_Device->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_Device->setText("异常");
                    break;
                case 11:
                    ui->L_1_SerialPort->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_1_SerialPort->setText("异常");
                    break;
                case 12:
                    ui->L_2_SerialPort->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_2_SerialPort->setText("异常");
                    break;
                case 13:
                    ui->L_3_SerialPort->setStyleSheet("QLabel{background-color: rgb(255, 255, 0);border-radius: 25px; border: 3px groove gray;border-style: outset;}");
                    ui->L_3_SerialPort->setText("异常");
                    break;
            }
            break;
    }
}


//标定勾选框操作信号
void MainWindow::on_CB_Calibration_stateChanged(int arg1)
{
    AdjustWindow();
}

//测试勾选框操作信号
void MainWindow::on_CB_AccuracyTest_stateChanged(int arg1)
{
    AdjustWindow();
}


//无线串口通信测试
void MainWindow::on_PB_TCPStateTest_clicked()
{
//    if(ReadCurrentWifi() != "相位标定设备专用"){
//        QMessageBox::information(NULL,"提示","指定WIFI未连接");
//        return;
//    }

    for(int i = 1; i < 7; i++){
        ColorStatusSettings(i,0);
    }
    ui->PB_TCPStateTest->setEnabled(0);

    emit p_runThread->sigTCPConnection();
    ui->PB_TCPStateTest->setText("测试中");
}


//获取当前已连接WIFI名称
QString MainWindow::ReadCurrentWifi(){
    QString WifiName;
    QProcess process;
    process.start("netsh", QStringList() << "wlan" << "show" << "interfaces");
    process.waitForFinished();
    QString output = process.readAllStandardOutput();
    QStringList lines = output.split('\n');
    for (const QString &line : lines) {
        if (line.contains("SSID") and !line.contains("BSSID")) {
            QStringList parts = line.split(':');
            if (parts.size() > 1) {
                WifiName = parts[1].trimmed();
            }
        }
    }
    if(WifiName.size() == 0){
        WifiName = "未连接";
    }
    return WifiName;
}


//连接指定WIFI
bool MainWindow::ConnectWIFI(QString WifiName){
    QProcess process;
    QString cmdStr = QString("netsh wlan connect name=%1").arg(WifiName);
    process.start(cmdStr);
    process.waitForStarted();
    process.waitForFinished();
    QString resStr = QString::fromLocal8Bit(process.readAllStandardOutput());
    if(resStr.contains(QStringLiteral("指定的网络无法用于连接"))){
        return false;
    }
    else{
        return true;
    }
}


//清空串口
bool MainWindow::ClearComputerSerialPort(){
    QProcess process;
    QStringList cmdStr = {"Get-PnpDevice -Class Ports -Status Unknown"};
    process.start("powershell.exe",cmdStr);
    process.waitForStarted();
    process.waitForFinished();

    QStringList cmdStr2 = {"Get-PnpDevice -Class Ports -Status Unknown | ForEach-Object { pnputil /remove-device  $_.InstanceId;}"};
    process.start("powershell.exe",cmdStr2);
    process.waitForStarted();
    process.waitForFinished();
    QString resStr = QString::fromLocal8Bit(process.readAllStandardOutput());
    qDebug()<<resStr;
    if(resStr.contains(QStringLiteral("已成功删除设备"))){
        return true;
    }
    else{
        return false;
    }
}


//轴急停
void MainWindow::on_PB_AxisEmergencyStop_clicked()
{
    if(ui->PB_DeviceConnection->text() != "已连接"){
        QMessageBox::information(NULL,"提示","设备未连接");
        return;
    }

    if(ui->PB_Test->text() != "开始测试"){
        p_runThread->flag = 0;
        slotTaksEnd(0);
    }

    int ret = zmccontrol->AxisEmergencyStop();
    if(ret == 1){
        QMessageBox::information(NULL,"提示","轴急停完成");
        return;
    }
}


//打开IP与端口设置界面
void MainWindow::on_PB_IPInterface_clicked()
{
    p_serialportip->show();
}


//持续获取控制卡数据
void MainWindow::slotTimer(){
    if(ui->PB_DeviceConnection->text() != "已连接"){
        return;
    }

    //获取位置
    float pos = zmccontrol->GetCurPos(1);
    ui->LB_CurrentPulse->setText(QString::number(-pos));

    //获取启动按钮状态
    bool StartSwitchStatus = zmccontrol->GetInState(2);

    if(StartSwitchStatus){
        if(ui->PB_Test->text() == "开始测试"){
            on_PB_Test_clicked();
        }
        else{
            bool QMessageBoxWidgt = 0;

            const QWidgetList widgets = QApplication::topLevelWidgets();
            for (QWidget *widget : widgets) {
                if (qobject_cast<QMessageBox*>(widget)) {
                    QMessageBoxWidgt = 1;
                }
            }

            if(QMessageBoxWidgt){
                QKeyEvent keyEvent(QEvent::KeyPress, Qt::Key_Return, Qt::NoModifier);
                QCoreApplication::sendEvent(this, &keyEvent);
            }
            else{
                p_runThread->flag = 0;
                slotTaksEnd(0);
            }
        }
    }


    //获取急停按钮状态
    bool EmergencyStopSwitchStatus = zmccontrol->GetInState(1);
    if(EmergencyStopSwitchStatus){
        if(ui->PB_Test->text() == "测试中"){
            p_runThread->flag = 0;
            slotTaksEnd(0);
        }
        int ret = zmccontrol->AxisEmergencyStop();
        if(ret == 1){
            QMessageBox::information(NULL,"提示","轴急停完成");
            return;
        }
    }
}

//MES系统上传
void MainWindow::on_PB_MESDataUpload_clicked()
{
    if(ui->PB_MESDataUpload->text() == "正在持续读取上传数据"){
        p_MESDataUploadThread->MESDataUploadFlag = false;
        ui->PB_MESDataUpload->setText("数据开始上传MES");
        ui->label_ProgramTitle_6->setText("未上传");
        return;
    }
    p_MESDataUploadThread->MESDataUploadFlag = true;
    ui->PB_MESDataUpload->setText("正在持续读取上传数据");
    ui->label_ProgramTitle_6->setText("上传中");
    emit p_MESDataUploadThread->sigScanFolderFiles();
}


//自动分配串口
bool MainWindow::SerialPortAutoAllocation(){
    QList<QString> SerialPortName = {};
    ui->CB_SerialPort_1->clear();
    ui->CB_SerialPort_2->clear();
    ui->CB_SerialPort_3->clear();
    ui->CB_SerialPort_1->addItem("");
    ui->CB_SerialPort_2->addItem("");
    ui->CB_SerialPort_3->addItem("");
    foreach(const QSerialPortInfo &info, QSerialPortInfo::availablePorts()){
        ui->CB_SerialPort_1->addItem(info.portName());
        ui->CB_SerialPort_2->addItem(info.portName());
        ui->CB_SerialPort_3->addItem(info.portName());
        SerialPortName << info.portName();
    }
    if(SerialPortName.size() == 0){
        QMessageBox::information(NULL,"提示","串口数量为0，无法测试");
        return false;
    }
    if(SerialPortName.size() < 3){
        int ret = QMessageBox::question(nullptr, "确认", "检测到串口号不足3个，是否继续测试", QMessageBox::Yes | QMessageBox::No);
        if (ret == QMessageBox::No) {
            return false;
        }
    }
    if(SerialPortName.size() > 3){
        QMessageBox::information(NULL,"提示","串口数量大于3个，无法进行自动分配，请手动分配");
        return false;
    }

    if(SerialPortName.size() == 1){
        ui->CB_SerialPort_1->setCurrentIndex(1);
    }
    if(SerialPortName.size() == 2){
        ui->CB_SerialPort_1->setCurrentIndex(1);
        ui->CB_SerialPort_2->setCurrentIndex(2);
    }
    if(SerialPortName.size() == 3){
        ui->CB_SerialPort_1->setCurrentIndex(1);
        ui->CB_SerialPort_2->setCurrentIndex(2);
        ui->CB_SerialPort_3->setCurrentIndex(3);
    }
    return true;
}


//刷新串口
void MainWindow::on_PB_RefreshSerialPort_clicked()
{
    p_runThread->Determineflag = 0;

    ui->CB_SerialPort_1->clear();
    ui->CB_SerialPort_2->clear();
    ui->CB_SerialPort_3->clear();
    ui->CB_SerialPort_1->addItem("");
    ui->CB_SerialPort_2->addItem("");
    ui->CB_SerialPort_3->addItem("");

    foreach(const QSerialPortInfo &info, QSerialPortInfo::availablePorts()){
        ui->CB_SerialPort_1->addItem(info.portName());
        ui->CB_SerialPort_2->addItem(info.portName());
        ui->CB_SerialPort_3->addItem(info.portName());
    }
}


void MainWindow::on_tabWidget_currentChanged(int index)
{
    CommunicationMode = index;
    p_runThread->CommunicationMode = index;
}


void MainWindow::on_PB_ClearSerialPort_clicked()
{
    if(ClearComputerSerialPort()){
        QMessageBox::information(NULL,"提示","串口清空成功");
    }
    else{
        QMessageBox::information(NULL,"提示","串口清空失败");
    }
}

void MainWindow::on_CB_MachineType_currentIndexChanged(int index)
{
    if(index == 1){
        ui->CB_DoubleDirection->setEnabled(1);
    }
    else{
        ui->CB_DoubleDirection->setEnabled(0);
    }
    MachineType = index;
    p_runThread->MachineType = index;

    AdjustWindow();
}

void MainWindow::on_CB_DoubleDirection_currentIndexChanged(int index)
{
    p_runThread->DoubleDirection = index;
}
